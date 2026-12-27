"""Exercise the deployed contract with moving riders and real signed webhooks."""
import argparse, asyncio, collections, hashlib, hmac, json, os, random, time, uuid
import httpx, sys

def headers(actor):
    return {"Authorization":"Bearer "+actor["token"]}

async def simulate(base, n_orders, n_riders, timeout, diagnostics=None):
    secret=os.environ["WEBHOOK_SECRET"]
    start=time.monotonic(); random.seed(42)
    prefix=str(uuid.uuid4())
    complete=set(); assigned={}; active=collections.Counter(); errors=[]; first_offer=[]; ready_times={}; claimed=set()
    orders={}
    gate=asyncio.Semaphore(12)
    def progress():
        return dict(created=len(orders),ready_requests=len(ready_times),assigned=len(assigned),
                    delivered=len(complete),errors=len(errors),seconds=round(time.monotonic()-start,1))
    if diagnostics is not None:
        diagnostics.update(snapshot=progress,errors=errors)
    async def monitor():
        while True:
            await asyncio.sleep(10)
            print(json.dumps(progress()),file=sys.stderr,flush=True)
    watcher=asyncio.create_task(monitor())
    async with httpx.AsyncClient(base_url=base,timeout=20,trust_env=False,limits=httpx.Limits(max_connections=32,max_keepalive_connections=32,keepalive_expiry=3)) as client:
        async def request(method,path,**kwargs):
            async with gate:
                r=await client.request(method,path,**kwargs)
            if r.status_code>=400:
                raise RuntimeError(f"{method} {path}: {r.status_code} {r.text[:200]}")
            return r.json()
        actors=await request("POST","/api/eval/actors",json={"riders":n_riders,"restaurants":5,"customers":min(n_orders,100),"near":{"lat":11.0168,"lng":76.9558},"rider_capacity":2})
        riders=actors["riders"]; restaurants=actors["restaurants"]; customers=actors["customers"]
        async def ping(r, i):
            lat=11.0168+0.003*random.uniform(-1,1); lng=76.9558+0.003*random.uniform(-1,1)
            await request("POST",f"/api/riders/{r['id']}/location",headers=headers(r),json={"lat":lat,"lng":lng})
        await asyncio.gather(*(ping(r,i) for i,r in enumerate(riders)))
        last_ping=time.monotonic()
        sem=asyncio.Semaphore(8)
        async def make(i):
            async with sem:
                customer=customers[i%len(customers)]; restaurant=restaurants[i%len(restaurants)]
                payload={"restaurant_id":restaurant["id"],"total":150,"pickup":{"lat":11.0168,"lng":76.9558},"delivery":{"lat":11.021,"lng":76.960}}
                o=await request("POST","/api/orders",headers={**headers(customer),"Idempotency-Key":f"{prefix}-{i}"},json=payload)
                oid=o["id"]; orders[oid]=customer
                raw=json.dumps({"id":f"{prefix}-pay-{i}","type":"payment.succeeded","data":{"order_id":oid,"amount":150}},separators=(",",":")).encode()
                t=str(int(time.time())); sig=hmac.new(secret.encode(),t.encode()+b"."+raw,hashlib.sha256).hexdigest()
                await request("POST","/api/payments/webhook",headers={"X-Signature":f"t={t},v1={sig}","Content-Type":"application/json"},content=raw)
                await request("POST",f"/api/orders/{oid}/status",headers=headers(restaurant),json={"status":"ACCEPTED"})
                ready_times[oid]=time.monotonic()
                await request("POST",f"/api/orders/{oid}/status",headers=headers(restaurant),json={"status":"READY"})
        async def rider_loop(r, i):
            last=last_ping
            await asyncio.sleep(.35*i/len(riders))
            while len(complete)<n_orders and time.monotonic()-start<timeout:
                try:
                    if time.monotonic()-last>=5:
                        await ping(r,i); last=time.monotonic()
                    offers=await request("GET",f"/api/riders/{r['id']}/offers",headers=headers(r))
                    for f in offers["offers"]:
                        oid=f["order_id"]
                        if oid not in orders or f["offer_id"] in claimed: continue
                        claimed.add(f["offer_id"])
                        result=await request("POST",f"/api/riders/{r['id']}/offers/{f['offer_id']}/accept",headers=headers(r))
                        if oid in assigned and assigned[oid]!=r["id"]: errors.append("Double assignment "+oid)
                        assigned[oid]=result["rider_id"]; active[r["id"]]+=1
                        if active[r["id"]]>r["capacity"]: errors.append("Capacity exceeded")
                        first_offer.append(time.monotonic()-ready_times.get(oid,time.monotonic()))
                        await request("POST",f"/api/orders/{oid}/status",headers=headers(r),json={"status":"PICKED_UP"})
                        await asyncio.sleep(.15)
                        await request("POST",f"/api/orders/{oid}/status",headers=headers(r),json={"status":"DELIVERED"})
                        complete.add(oid); active[r["id"]]-=1
                except Exception as e:
                    errors.append(type(e).__name__+" "+str(e))
                await asyncio.sleep(.5)
        tasks=[asyncio.create_task(rider_loop(r,i)) for i,r in enumerate(riders)]
        try: await asyncio.gather(*(make(i) for i in range(n_orders)))
        except BaseException:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
            raise
        await asyncio.gather(*tasks)
        completed_in=time.monotonic()-start
        if completed_in>timeout: errors.append("Delivery deadline exceeded")
        results=await asyncio.gather(*(request("GET",f"/api/orders/{oid}",headers=headers(c)) for oid,c in orders.items()))
        if any(x["status"]!="DELIVERED" for x in results): errors.append("Incomplete orders")
        report={"delivery_seconds":round(completed_in,2),"orders":n_orders,"riders":n_riders,"delivered":len(complete),"unique_assigned":len(assigned),"elapsed_seconds":round(time.monotonic()-start,2),"mean_ready_to_accept_seconds":round(sum(first_offer)/max(1,len(first_offer)),3),"errors":errors[:30],"error_count":len(errors)}
        watcher.cancel()
        print(json.dumps(report,indent=2))
        return len(complete)==n_orders and not errors
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--base",default="http://127.0.0.1:8000");p.add_argument("--orders",type=int,default=200);p.add_argument("--riders",type=int,default=100);p.add_argument("--timeout",type=int,default=120);a=p.parse_args()
    diagnostics={}
    try:
        raise SystemExit(0 if asyncio.run(asyncio.wait_for(simulate(a.base,a.orders,a.riders,a.timeout,diagnostics),timeout=a.timeout)) else 1)
    except asyncio.TimeoutError:
        print(json.dumps({"success":False,"error":"Benchmark deadline exceeded","timeout":a.timeout,"progress":diagnostics["snapshot"](),"first_errors":diagnostics["errors"][:3]}))
        raise SystemExit(1)
