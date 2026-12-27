"""HTTP-only load test: 100 riders with independent five-second GPS heartbeats."""
import argparse
import asyncio
import collections
import hashlib
import hmac
import json
import os
import random
import sys
import time
import uuid

from http_transport import Transport


def headers(actor):
    return {"Authorization": "Bearer " + actor["token"]}


class Metrics:
    def __init__(self):
        self.samples = collections.defaultdict(list)

    def record(self, group, queued, elapsed, server_ms):
        self.samples[group].append((queued * 1000, elapsed * 1000, server_ms))

    def summary(self):
        def percentile(values, p):
            values = sorted(values)
            return round(values[min(len(values)-1,int((len(values)-1)*p))], 1)
        out = {}
        for group, values in self.samples.items():
            out[group] = {
                "requests": len(values),
                "queue_p95_ms": percentile([v[0] for v in values], .95),
                "http_p50_ms": percentile([v[1] for v in values], .5),
                "http_p95_ms": percentile([v[1] for v in values], .95),
            }
            server_times = [v[2] for v in values if v[2] is not None]
            if server_times:
                out[group]["server_p95_ms"] = percentile(server_times, .95)
        return out


async def simulate(base, n_orders, n_riders, timeout, diagnostics=None, poll_interval=1.5, transport="aiohttp"):
    secret = os.environ["WEBHOOK_SECRET"]
    start = time.monotonic()
    random.seed(42)
    prefix = str(uuid.uuid4())
    complete, claimed = set(), set()
    assigned, orders, ready_times = {}, {}, {}
    active = collections.Counter()
    errors, first_offer = [], []
    metrics = Metrics()
    # Separate budgets keep empty-offer reads from blocking useful work.
    # Scale GPS concurrency with rider count: 24 connections were enough
    # for 100 riders, but not 300 riders at the measured Windows latency.
    budgets = {"order":16,"delivery":20,"gps":min(96,max(24,(n_riders+3)//4)),
               "poll":min(64,max(24,(n_riders+7)//8)),"verify":20}
    gates = {name: asyncio.Semaphore(size) for name,size in budgets.items()}
    gps_last = {}
    gps_counts = collections.Counter()
    gps_gaps = []
    gps_ack_delay = []
    skipped = collections.Counter()

    def heartbeat_report():
        gaps=sorted(gps_gaps)
        ack=sorted(gps_ack_delay)
        return {
            "riders_with_updates":len(gps_counts),
            "updates":sum(gps_counts.values()),
            "min_updates_per_rider":min(gps_counts.values(),default=0) if len(gps_counts)==n_riders else 0,
            "gap_samples":len(gaps),
            "riders_with_gap_samples":sum(n>=2 for n in gps_counts.values()),
            "schedule_to_ack_p95_ms":round(ack[int((len(ack)-1)*.95)]*1000,1) if ack else None,
            "gap_p95_seconds":round(gaps[int((len(gaps)-1)*.95)],3) if gaps else None,
            "max_gap_seconds":round(max(gaps),3) if gaps else None,
            "gaps_over_6_seconds":sum(gap>6 for gap in gaps),
            "skipped_slots":sum(skipped.values())
        }
    groups = collections.defaultdict(int)
    def progress():
        return dict(created=len(orders), ready_requests=len(ready_times),
                    assigned=len(assigned), delivered=len(complete), errors=len(errors),
                    gps_updates=groups["gps"], offer_polls=groups["poll"],
                    seconds=round(time.monotonic()-start, 1))

    if diagnostics is not None:
        diagnostics.update(snapshot=progress, errors=errors, timings=metrics.summary, gps=heartbeat_report)

    async def monitor():
        while True:
            await asyncio.sleep(10)
            print(json.dumps(progress()), file=sys.stderr, flush=True)

    async with Transport(base,budgets,transport) as client:

        async def request(group, method, path, **kwargs):
            queued_at = time.monotonic()
            async with gates[group]:
                sent_at = time.monotonic()
                response,server = await client.request(group,method,path,**kwargs)
                took = time.monotonic()-sent_at
            metrics.record(group, sent_at-queued_at, took, float(server) if server else None)
            groups[group] += 1
            return response

        watcher = asyncio.create_task(monitor())
        tasks = []
        try:
            actors = await request("order","POST","/api/eval/actors",
                json={"riders":n_riders,"restaurants":5,"customers":min(n_orders,100),
                      "near":{"lat":11.0168,"lng":76.9558},"rider_capacity":2})
            riders, restaurants, customers = (actors[k] for k in ("riders","restaurants","customers"))

            async def make(i):
                customer,restaurant=customers[i%len(customers)],restaurants[i%len(restaurants)]
                payload={"restaurant_id":restaurant["id"],"total":150,
                         "pickup":{"lat":11.0168,"lng":76.9558},
                         "delivery":{"lat":11.021,"lng":76.960}}
                o=await request("order","POST","/api/orders",headers={**headers(customer),
                    "Idempotency-Key":f"{prefix}-{i}"},json=payload)
                oid=o["id"]; orders[oid]=customer
                raw=json.dumps({"id":f"{prefix}-pay-{i}","type":"payment.succeeded",
                     "data":{"order_id":oid,"amount":150}},separators=(",",":")).encode()
                t=str(int(time.time())); sig=hmac.new(secret.encode(),t.encode()+b"."+raw,hashlib.sha256).hexdigest()
                await request("order","POST","/api/payments/webhook",
                    headers={"X-Signature":f"t={t},v1={sig}","Content-Type":"application/json"},content=raw)
                await request("order","POST",f"/api/orders/{oid}/status",
                    headers=headers(restaurant),json={"status":"ACCEPTED"})
                ready_times[oid]=time.monotonic()
                await request("order","POST",f"/api/orders/{oid}/status",
                    headers=headers(restaurant),json={"status":"READY"})

            async def producer(index):
                for i in range(index,n_orders,budgets["order"]):
                    await make(i)

            async def moving_rider(r,i):
                # Seeded actors already have a location. Spread the first real
                # ping across the next 5 seconds, then maintain each cadence.
                await asyncio.sleep(5*i/len(riders))
                next_ping=time.monotonic()
                while len(complete)<n_orders:
                    lat=11.0168+0.003*random.uniform(-1,1)
                    lng=76.9558+0.003*random.uniform(-1,1)
                    result=await request("gps","POST",f"/api/riders/{r['id']}/location",
                        headers=headers(r),json={"lat":lat,"lng":lng})
                    gps_ack_delay.append(max(0,time.monotonic()-next_ping))
                    stamp=result["timestamp"]
                    if r["id"] in gps_last:
                        gps_gaps.append(stamp-gps_last[r["id"]])
                    gps_last[r["id"]]=stamp
                    gps_counts[r["id"]]+=1
                    next_ping+=5
                    while next_ping<=time.monotonic():
                        next_ping+=5
                        skipped[r["id"]]+=1
                    await asyncio.sleep(max(0,next_ping-time.monotonic()))

            async def rider_loop(r,i):
                await asyncio.sleep(poll_interval*i/len(riders))
                rp=f"/api/riders/{r['id']}"
                while len(complete)<n_orders:
                    try:
                        offers=await request("poll","GET",rp+"/offers",headers=headers(r))
                        for f in offers["offers"]:
                            oid=f["order_id"]
                            if oid not in orders or f["offer_id"] in claimed:
                                continue
                            claimed.add(f["offer_id"])
                            result=await request("delivery","POST",rp+"/offers/"+f["offer_id"]+"/accept",headers=headers(r))
                            if oid in assigned and assigned[oid]!=r["id"]:
                                errors.append("Double assignment "+oid)
                            assigned[oid]=result["rider_id"]
                            if result["rider_id"]!=r["id"]:
                                errors.append("Wrong rider returned "+oid)
                            active[r["id"]]+=1
                            if active[r["id"]]>r["capacity"]:
                                errors.append("Capacity exceeded")
                            first_offer.append(time.monotonic()-ready_times[oid])
                            for state in ("PICKED_UP","DELIVERED"):
                                result=await request("delivery","POST",f"/api/orders/{oid}/status",
                                    headers=headers(r),json={"status":state})
                                if result["status"]!=state:
                                    errors.append("Unexpected status "+oid)
                                if state=="PICKED_UP":
                                    await asyncio.sleep(.15)
                            complete.add(oid)
                            active[r["id"]]-=1
                    except Exception as e:
                        errors.append(type(e).__name__+" "+str(e))
                    await asyncio.sleep(poll_interval)

            gps_tasks=[asyncio.create_task(moving_rider(r,i)) for i,r in enumerate(riders)]
            rider_tasks=[asyncio.create_task(rider_loop(r,i)) for i,r in enumerate(riders)]
            order_tasks=[asyncio.create_task(producer(i)) for i in range(min(budgets["order"],n_orders))]
            tasks=gps_tasks+rider_tasks+order_tasks
            # Surface producer/heartbeat errors promptly rather than masking
            # failed requests as a timeout.
            async def finished():
                while len(complete)<n_orders:
                    for task in tasks:
                        if task.done() and not task.cancelled():
                            task.result()
                    await asyncio.sleep(.1)
            await finished()
            completed_in=time.monotonic()-start
            await asyncio.gather(*order_tasks)
            for task in gps_tasks+rider_tasks:
                task.cancel()
            await asyncio.gather(*gps_tasks,*rider_tasks,return_exceptions=True)
            results=await asyncio.gather(*(request("verify","GET",f"/api/orders/{oid}",headers=headers(c))
                for oid,c in orders.items()))
            if len(results)!=n_orders or any(o["status"]!="DELIVERED" for o in results):
                errors.append("Incomplete orders")
            if any(assigned.get(o["id"])!=o["rider_id"] for o in results):
                errors.append("Persisted assignment mismatch")
            if time.monotonic()-start>timeout:
                errors.append("Benchmark deadline exceeded")
            report={"delivery_seconds":round(completed_in,2),"orders":n_orders,"riders":n_riders,
                    "delivered":len(complete),"unique_assigned":len(assigned),
                    "elapsed_seconds":round(time.monotonic()-start,2),
                    "mean_ready_to_accept_seconds":round(sum(first_offer)/max(1,len(first_offer)),3),
                    "gps_updates":groups["gps"],"offer_polls":groups["poll"],
                    "errors":errors[:30],"error_count":len(errors),"transport":transport,
                    "gps_cadence":heartbeat_report(),"timings":metrics.summary()}
            print(json.dumps(report,indent=2))
            return len(complete)==n_orders and len(assigned)==n_orders and not errors
        finally:
            watcher.cancel()
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(watcher,*tasks,return_exceptions=True)


async def main(args):
    diagnostics={}
    try:
        return await asyncio.wait_for(simulate(args.base,args.orders,args.riders,args.timeout,
                                     diagnostics,args.poll_interval,args.transport),timeout=args.timeout)
    except Exception as exc:
        print(json.dumps({"success":False,"error":"Benchmark deadline exceeded" if isinstance(exc,TimeoutError)
            else f"{type(exc).__name__}: {exc}","timeout":args.timeout,
            "progress":diagnostics.get("snapshot",lambda:{})(),
            "first_errors":diagnostics.get("errors",[])[:3],
            "gps_cadence":diagnostics.get("gps",lambda:{})(),
            "timings":diagnostics.get("timings",lambda:{})()},indent=2))
        return False


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--base",default="http://127.0.0.1:8000")
    p.add_argument("--orders",type=int,default=200)
    p.add_argument("--riders",type=int,default=100)
    p.add_argument("--timeout",type=int,default=120)
    p.add_argument("--poll-interval",type=float,default=1.5)
    p.add_argument("--transport",choices=["aiohttp","httpx"],default="aiohttp")
    args=p.parse_args()
    if min(args.orders,args.riders,args.timeout,args.poll_interval)<=0:
        p.error("All workload parameters must be positive")
    raise SystemExit(0 if asyncio.run(main(args)) else 1)
