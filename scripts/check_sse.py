"""Smoke test against a running evaluation instance."""
import os,sys,time,uuid,json,hmac,hashlib,httpx,threading
base=sys.argv[1] if len(sys.argv)>1 else "http://127.0.0.1:8000"
with httpx.Client(base_url=base,timeout=10,trust_env=False) as c:
    def post(path,data=None,headers=None,content=None):
        kw={"headers":headers or {}}
        if content is not None: kw["content"]=content
        else: kw["json"]=data
        r=c.post(path,**kw);r.raise_for_status();return r.json()
    def head(a):return {"Authorization":"Bearer "+a["token"]}
    a=post("/api/eval/actors",{"riders":1,"restaurants":1,"customers":1,"near":{"lat":11,"lng":77},"rider_capacity":2})
    cust,rest,rider=[a[k][0] for k in ("customers","restaurants","riders")]
    o=post("/api/orders",{"restaurant_id":rest["id"],"total":50},{**head(cust),"Idempotency-Key":str(uuid.uuid4())});oid=o["id"]
    raw=json.dumps({"id":str(uuid.uuid4()),"type":"payment.succeeded","data":{"order_id":oid,"amount":50}}).encode()
    t=str(int(time.time()));sig=hmac.new(os.environ["WEBHOOK_SECRET"].encode(),t.encode()+b"."+raw,hashlib.sha256).hexdigest()
    post("/api/payments/webhook",headers={"X-Signature":f"t={t},v1={sig}"},content=raw)
    for status in ("ACCEPTED","READY"):post(f"/api/orders/{oid}/status",{"status":status},head(rest))
    for _ in range(30):
        offers=c.get(f"/api/riders/{rider['id']}/offers",headers=head(rider)).json()["offers"]
        if offers:break
        time.sleep(.2)
    assert offers,"Offer unavailable"
    post(f"/api/riders/{rider['id']}/offers/{offers[0]['offer_id']}/accept",headers=head(rider))
    with c.stream("GET",f"/api/orders/{oid}/track",headers=head(cust)) as response:
        response.raise_for_status()
        assert response.headers["content-type"].startswith("text/event-stream")
        lines=response.iter_lines()
        first=next(json.loads(x[6:]) for x in lines if x.startswith("data: "))
        assert first["event"]=="snapshot" and first["rider_id"]==rider["id"]
        def move():
            with httpx.Client(base_url=base,trust_env=False) as worker:
                worker.post(f"/api/riders/{rider['id']}/location",headers=head(rider),json={"lat":11.002,"lng":77.004}).raise_for_status()
        thread=threading.Thread(target=move);thread.start();thread.join()
        for line in lines:
            if line.startswith("data: "):
                result=json.loads(line[6:])
                if result["event"]=="location":
                    assert result["rider_location"]["lat"]==11.002
                    assert result["eta_seconds"]>0
                    print("PASS: SSE initial snapshot, authenticated location update and ETA",result["eta_seconds"])
                    break
