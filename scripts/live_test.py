"""Run from repo root with the same environment as the local demo server."""
import argparse, hashlib, hmac, json, os, secrets, time, uuid
from urllib.parse import urlsplit
from pathlib import Path
import httpx

root = Path(__file__).resolve().parents[1]
if (root / ".env").exists():
    try:
        from dotenv import load_dotenv
    except ImportError:
        # Export WEBHOOK_SECRET in the shell if python-dotenv is not installed.
        pass
    else:
        load_dotenv(root / ".env")
base = "http://127.0.0.1:8000"
checks = []
started = time.monotonic()

def check(label, ok):
    if not ok:
        raise ValueError(label)
    checks.append(label)
    print("PASS", label, flush=True)

def run(c):
    def call(path, actor=None, data=None, expected=200, method="POST", **kwargs):
        headers = kwargs.pop("headers", {})
        if actor:
            headers["Authorization"] = "Bearer " + actor["token"]
        r = c.request(method, path, json=data, headers=headers, **kwargs)
        if r.status_code != expected:
            raise ValueError(f"{method} {path} expected {expected}, got {r.status_code}")
        return r.json()

    check("Backend health", call("/health", method="GET")["status"] == "ok")
    check("Dashboard and Swagger", all(c.get(p).status_code == 200 for p in ("/", "/docs")))
    secret = os.getenv("WEBHOOK_SECRET")
    if not secret:
        raise ValueError("Set WEBHOOK_SECRET in .env before running")
    lat = 10 + secrets.randbelow(30000)/10000
    lng = 75 + secrets.randbelow(30000)/10000
    actors = call("/api/eval/actors", data=dict(riders=1, restaurants=1, customers=2,
                  rider_capacity=2, near=dict(lat=lat,lng=lng)))
    customer, other = actors["customers"]
    restaurant, rider = actors["restaurants"][0], actors["riders"][0]
    key = str(uuid.uuid4())
    def create():
        return call("/api/orders", customer, dict(restaurant_id=restaurant["id"], total=100,
                    delivery=dict(lat=lat+.01,lng=lng)), 201, headers={"Idempotency-Key":key})
    oid = create()["id"]
    path = "/api/orders/"+oid
    check("Idempotent order creation", create()["id"] == oid)
    check("Customer isolation", "error" in call(path, other, expected=403, method="GET"))
    def status(state, actor, code=200):
        return call(path+"/status", actor, {"status":state}, code)
    check("Unpaid acceptance blocked", "error" in status("ACCEPTED",restaurant,409))
    raw = json.dumps(dict(id=key,type="payment.succeeded",data=dict(order_id=oid,amount=100))).encode()
    t = str(int(time.time()))
    digest = hmac.new(secret.encode(),t.encode()+b"."+raw,hashlib.sha256).hexdigest()
    def pay(sig, code):
        return call("/api/payments/webhook", content=raw, expected=code,
                    headers={"X-Signature":f"t={t},v1={sig}","Content-Type":"application/json"})
    check("Forged payment rejected", "error" in pay("invalid",401))
    check("Signed payment accepted", pay(digest,200)["received"])
    check("Replay rejected", "error" in pay(digest,409))
    status("ACCEPTED",restaurant)
    rp = "/api/riders/"+rider["id"]
    call(rp+"/location",rider,dict(lat=lat,lng=lng))
    status("READY",restaurant)
    deadline = time.monotonic()+10
    while time.monotonic()<deadline:
        offers = call(rp+"/offers", rider, method="GET")["offers"]
        offer = next((f for f in offers if f["order_id"]==oid),None)
        if offer:
            break
        time.sleep(.25)
    else:
        raise ValueError("No matching offer within 10 seconds")
    accepted = call(rp+"/offers/"+offer["offer_id"]+"/accept",rider)
    check("Async dispatch and acceptance", accepted["rider_id"]==rider["id"])
    status("PICKED_UP",rider)
    call(rp+"/location",rider,dict(lat=lat,lng=lng))
    with c.stream("GET",path+"/track",headers={"Authorization":"Bearer "+customer["token"]}) as stream:
        stream.raise_for_status()
        events = (json.loads(line[6:]) for line in stream.iter_lines() if line.startswith("data: "))
        first = next(events)
        check("SSE snapshot", first["status"]=="PICKED_UP" and first["eta_seconds"] is not None)
        for i in range(1,4):
            time.sleep(1)
            call(rp+"/location",rider,dict(lat=lat+.002*i,lng=lng))
            event = next(events)
            check(f"GPS update {i} and decreasing ETA", event["event"]=="location" and
                  event["eta_seconds"] < first["eta_seconds"])
            first = event
    routes=[]
    for question,lang in [("Where is my order?","en"),("ஏன் தாமதம்?","ta"),("Eppo varum?","tanglish")]:
        ans = call("/api/support/ask", customer, dict(order_id=oid,question=question))
        check("Verified support "+lang, ans["language"]==lang and ans["status"]=="PICKED_UP"
              and {x["name"] for x in ans["tool_calls"]}=={"get_order_status","classify_delay"})
        routes.append(ans["routing"])
        print("  Routing:", ans["routing"])
    check("Delivery completed",status("DELIVERED",rider)["status"]=="DELIVERED")
    check("Terminal state protected","error" in status("CANCELLED",customer,409))
    return routes

if __name__=="__main__":
    parser=argparse.ArgumentParser(description="Exercise an isolated local or deployed evaluation API")
    parser.add_argument("--base",default=base,help="Service base URL; use HTTPS for remote hosts")
    args=parser.parse_args()
    target_url=urlsplit(args.base)
    if (target_url.scheme not in ("http","https") or not target_url.hostname
        or target_url.username or target_url.password or target_url.query or target_url.fragment):
        parser.error("Provide a service URL without credentials, query or fragment")
    if target_url.scheme!="https" and target_url.hostname not in ("127.0.0.1","localhost","::1"):
        parser.error("Use HTTPS for remote evaluation to protect actor tokens")
    base=args.base.rstrip("/")
    report={"passed":checks,"success":False}
    try:
        with httpx.Client(base_url=base,trust_env=False,timeout=12) as client:
            report["routing"]=run(client)
        report["success"]=True
    except Exception as exc:
        report["failure"]=str(exc) if type(exc) is ValueError else type(exc).__name__
        print("FAIL",report["failure"])
    report["seconds"]=round(time.monotonic()-started,2)
    target=root/".venv"/"live-test-report.json"
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(len(checks),"passed. Report:",target)
    raise SystemExit(0 if report["success"] else 1)
