"""Kill and restart only a disposable local test server; preserve its database."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time
import httpx

from stress_local import root, cleanup


def auth(actor):
    return {"Authorization": "Bearer " + actor["token"]}


class RecoveryTest:
    def __init__(self, folder):
        self.folder = folder
        self.env = dict(os.environ, DB_PATH=str(folder / "recovery.db"), ENABLE_EVAL="true",
                        JWT_SECRET=secrets.token_hex(32), WEBHOOK_SECRET=secrets.token_hex(32))
        self.server = self.client = None
        self.checks = []

    def start(self):
        for name in ("port", "stop"):
            (self.folder / name).unlink(missing_ok=True)
        self.server = subprocess.Popen(
            [sys.executable, str(root / "scripts/stress_local.py"), "serve", str(self.folder)],
            cwd=root, env=self.env)
        with httpx.Client(trust_env=False, timeout=1) as probe:
            for _ in range(150):
                if self.server.poll() is not None:
                    raise RuntimeError("Test server exited")
                try:
                    base = "http://127.0.0.1:" + (self.folder / "port").read_text().strip()
                    if probe.get(base + "/health").status_code == 200:
                        self.client = httpx.Client(base_url=base, trust_env=False, timeout=12)
                        return
                except (FileNotFoundError, httpx.TransportError, httpx.InvalidURL):
                    pass
                time.sleep(.2)
        raise RuntimeError("Test server did not become healthy")

    def stop(self, crash=False):
        if self.client:
            self.client.close()
            self.client = None
        if self.server and self.server.poll() is None:
            if crash:
                self.server.kill()
            else:
                (self.folder / "stop").touch()
            try:
                self.server.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.server.kill()
                self.server.wait(timeout=10)

    def check(self, name, condition):
        if not condition:
            raise AssertionError(name)
        self.checks.append(name)
        print("PASS", name, flush=True)

    def call(self, method, path, actor=None, code=200, **kwargs):
        headers = kwargs.pop("headers", {})
        if actor:
            headers.update(auth(actor))
        res = self.client.request(method, path, headers=headers, **kwargs)
        if res.status_code != code:
            raise AssertionError(f"{method} {path}: expected {code}, got {res.status_code}: {res.text[:250]}")
        return res.json()

    def run(self):
        self.start()
        near = {"lat": 11.0168, "lng": 76.9558}
        actors = self.call("POST", "/api/eval/actors", json={
            "riders": 2, "restaurants": 1, "customers": 1, "rider_capacity": 1, "near": near})
        customer, restaurant = actors["customers"][0], actors["restaurants"][0]
        riders = actors["riders"]
        body = {"restaurant_id": restaurant["id"], "total": 100, "pickup": near,
                "delivery": {"lat": 11.021, "lng": 76.96}}

        def create(key):
            return self.call("POST", "/api/orders", customer, code=201,
                             headers={"Idempotency-Key": key}, json=body)

        def pay(oid, key, code=200):
            raw = json.dumps({"id": key, "type": "payment.succeeded",
                              "data": {"order_id": oid, "amount": 100}}, separators=(",", ":")).encode()
            stamp = str(int(time.time()))
            sig = hmac.new(self.env["WEBHOOK_SECRET"].encode(),
                           stamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
            return self.call("POST", "/api/payments/webhook", code=code, content=raw,
                             headers={"X-Signature": f"t={stamp},v1={sig}",
                                      "Content-Type": "application/json"})

        def state(oid, status, actor):
            return self.call("POST", f"/api/orders/{oid}/status", actor, json={"status": status})

        def inspect(oid):
            return self.call("GET", f"/api/orders/{oid}", customer)

        def ready(key):
            oid = create(key)["id"]
            pay(oid, key)
            state(oid, "ACCEPTED", restaurant)
            state(oid, "READY", restaurant)
            return oid

        def offers(rider):
            return self.call("GET", f"/api/riders/{rider['id']}/offers", rider)["offers"]

        def find_offer(oid, timeout=12):
            until = time.monotonic() + timeout
            while time.monotonic() < until:
                for rider in riders:
                    for offer in offers(rider):
                        if offer["order_id"] == oid:
                            return rider, offer
                time.sleep(.1)
            raise AssertionError("No pending offer for " + oid)

        def accept(rider, offer):
            return self.call("POST", f"/api/riders/{rider['id']}/offers/{offer['offer_id']}/accept", rider)

        first = ready("recovery-first")
        rider_a, offer_a = find_offer(first)
        accept(rider_a, offer_a)
        state(first, "PICKED_UP", rider_a)
        # Obtain a real SSE cursor, then create an event that must survive the crash.
        with self.client.stream("GET", f"/api/orders/{first}/track", headers=auth(customer)) as stream:
            stream.raise_for_status()
            cursor = next(line[4:] for line in stream.iter_lines() if line.startswith("id: "))
        gps = {"lat": 11.018, "lng": 76.957}
        self.call("POST", f"/api/riders/{rider_a['id']}/location", rider_a, json=gps)
        second = ready("recovery-second")
        rider_b, offer_b = find_offer(second)
        third = ready("recovery-third")
        self.check("Before crash: both rider capacities reserved and third order waiting",
                   rider_a["id"] != rider_b["id"] and inspect(third)["rider_id"] is None)
        # Kill the server process, not the user's app or database. No graceful shutdown.
        self.stop(crash=True)
        self.check("Abrupt process termination", self.server.poll() is not None)
        began = time.monotonic()
        self.start()
        restart_seconds = round(time.monotonic() - began, 3)
        a, b, c = map(inspect, (first, second, third))
        self.check("Paid picked-up order and original rider survived restart",
                   a["paid"] and a["status"] == "PICKED_UP" and a["rider_id"] == rider_a["id"])
        self.check("Both other paid orders remain READY",
                   b["paid"] and c["paid"] and b["status"] == c["status"] == "READY")
        self.check("Idempotency key survived restart", create("recovery-first")["id"] == first)
        self.check("Payment replay rejected after restart",
                   pay(first, "recovery-first", 409)["error"]["code"] == "REPLAYED_EVENT")
        self.check("Latest GPS survived restart", a["rider_location"]["lat"] == gps["lat"])
        with self.client.stream("GET", f"/api/orders/{first}/track",
                                headers={**auth(customer), "Last-Event-ID": cursor}) as stream:
            stream.raise_for_status()
            event = next(json.loads(line[6:]) for line in stream.iter_lines() if line.startswith("data: "))
            self.check("Durable SSE event replay after reconnect",
                       event["event"] == "location" and event["rider_location"]["lat"] == gps["lat"])
        self.check("Pending offer survived restart",
                   any(f["offer_id"] == offer_b["offer_id"] for f in offers(rider_b)))
        self.check("Recovered pending offer can be accepted", accept(rider_b, offer_b)["rider_id"] == rider_b["id"])
        self.check("Picked-up order can finish after restart", state(first, "DELIVERED", rider_a)["status"] == "DELIVERED")
        rider_c, offer_c = find_offer(third)
        self.check("Durable waiting job dispatched after capacity freed", accept(rider_c, offer_c)["id"] == third)
        for oid, rider in ((second, rider_b), (third, rider_c)):
            state(oid, "PICKED_UP", rider)
            state(oid, "DELIVERED", rider)
        self.check("All three orders delivered", all(inspect(oid)["status"] == "DELIVERED"
                                                     for oid in (first, second, third)))
        self.stop()
        db = sqlite3.connect(self.env["DB_PATH"])
        try:
            self.check("SQLite integrity check", db.execute("PRAGMA integrity_check").fetchone()[0] == "ok")
            self.check("No duplicate payments, accepted assignments or remaining jobs",
                       db.execute("SELECT count(*) FROM payments").fetchone()[0] == 3
                       and db.execute("SELECT count(*) FROM offers WHERE state='ACCEPTED'").fetchone()[0] == 3
                       and db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 0
                       and db.execute("SELECT count(*) FROM orders WHERE status='DELIVERED'").fetchone()[0] == 3)
        finally:
            db.close()
        return restart_seconds


def main():
    folder = Path(tempfile.mkdtemp(prefix="tomato-recovery-"))
    test = RecoveryTest(folder)
    report = {"success": False, "checks": test.checks}
    began = time.monotonic()
    try:
        report["restart_seconds"] = test.run()
        report["success"] = True
    except Exception as exc:
        report["failure"] = str(exc)
    finally:
        test.stop()
        cleanup(folder)
    report["elapsed_seconds"] = round(time.monotonic() - began, 2)
    print(json.dumps(report, indent=2))
    return 0 if report["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
