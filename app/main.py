import asyncio, hashlib, hmac, json, logging, os, threading, time
from collections import defaultdict,deque
from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse, HTMLResponse
from fastapi.security import HTTPBearer
from starlette.exceptions import HTTPException as StarletteHTTPException
from . import operations, config, db, dispatch, support, model_router
from .db import tx
from .writes import WriteBatcher
from .domain import *
from .schemas import *
from .security import *

@asynccontextmanager
async def lifespan(app):
    if len(config.JWT_SECRET)<24 or not config.WEBHOOK_SECRET:
        raise RuntimeError("Set JWT_SECRET (at least 24 characters) and WEBHOOK_SECRET")
    db.init()
    stop=threading.Event()
    app.state.monitor=dispatch.Monitor()
    worker=threading.Thread(target=dispatch.run,args=(stop,app.state.monitor),daemon=True,name="dispatch")
    app.state.worker=worker
    worker.start()
    app.state.writes=WriteBatcher()
    try:
        yield
    finally:
        await app.state.writes.close()
        stop.set()
        worker.join(timeout=5)
        db.close_idle()

app=FastAPI(title="Tomato Live",version="1.0.0",description="Order dispatch, payment verification and live delivery tracking.",lifespan=lifespan)
bearer=HTTPBearer(auto_error=False)
def current(request:Request, _=Depends(bearer)):
    return auth(request)

@app.exception_handler(StarletteHTTPException)
async def http_error(request,exc):
    detail=exc.detail if isinstance(exc.detail,dict) else {"code":"HTTP_ERROR","message":str(exc.detail)}
    return JSONResponse({"error":detail},status_code=exc.status_code)
@app.exception_handler(RequestValidationError)
async def validation_error(request,exc):
    fields=[{"field":".".join(map(str,e["loc"])),"message":e["msg"]} for e in exc.errors()]
    return JSONResponse({"error":{"code":"VALIDATION_ERROR","message":"Invalid request","details":fields}},status_code=422)
@app.exception_handler(Exception)
async def unexpected_error(request,exc):
    logging.exception("Unhandled request error")
    return JSONResponse({"error":{"code":"INTERNAL_ERROR","message":"Internal server error"}},status_code=500)

# In-process token/IP sliding window; high enough for the evaluation simulator.
windows={}
rate_lock=threading.Lock()
class RateLimitMiddleware:
    """Keep the sliding window and response timing without per-request task groups."""
    def __init__(self,app):
        self.app=app

    async def __call__(self,scope,receive,send):
        path=scope.get("path","")
        if scope["type"]!="http" or not path.startswith("/api/"):
            return await self.app(scope,receive,send)
        began=time.perf_counter()
        t=time.monotonic()
        request=Request(scope,receive=receive)
        authorization=request.headers.get("Authorization","")
        ident=request.client.host if request.client else "unknown"
        group="auth" if path.startswith("/api/auth") else "eval" if path=="/api/eval/actors" else "api"
        if authorization.startswith("Bearer "):
            try:
                claims=jwt.decode(authorization[7:],config.JWT_SECRET,algorithms=["HS256"],
                                  options={"require":["exp","sub","role"]})
                if group=="api" and path!="/api/payments/webhook":
                    ident=claims["sub"]
                # Request-local verified claims; the endpoint still checks the live actor row.
                scope.setdefault("state",{})["verified_auth_claims"]=claims
            except jwt.PyJWTError:
                pass
        limit=20 if group=="auth" else 10 if group=="eval" else 1800
        key=(ident,group)
        with rate_lock:
            if len(windows)>5000:
                for k in list(windows):
                    if not windows[k] or windows[k][-1]<t-60: del windows[k]
            q=windows.setdefault(key,deque())
            while q and q[0]<t-60: q.popleft()
            limited=len(q)>=limit
            if not limited:
                q.append(t)
        async def timed_send(message):
            if message["type"]=="http.response.start":
                original=message.get("headers",[])
                message["headers"]=[*(h for h in original if h[0].lower()!=b"cache-control"),
                    (b"cache-control",b"no-store"),
                    (b"x-content-type-options",b"nosniff"),
                    (b"x-frame-options",b"DENY"),
                    (b"referrer-policy",b"no-referrer"),
                    (b"x-process-time-ms",f"{(time.perf_counter()-began)*1000:.2f}".encode())]
            await send(message)
        if limited:
            response=JSONResponse({"error":{"code":"RATE_LIMITED","message":"Try again shortly"}},
                                  status_code=429,headers={"Retry-After":"60"})
            return await response(scope,receive,timed_send)
        # HTTP mutations are deliberately small JSON documents. Check declared
        # and actual bytes before the framework buffers/parses the body. Raw
        # webhook bytes are replayed unchanged for HMAC verification.
        if scope.get("method") in ("POST","PUT","PATCH"):
            max_body=65536 if path=="/api/payments/webhook" else 262144
            async def too_large():
                response=JSONResponse({"error":{"code":"BODY_TOO_LARGE","message":"Request body too large"}},status_code=413)
                await response(scope,receive,timed_send)
            declared=request.headers.get("content-length")
            if declared is not None:
                try:
                    length=int(declared)
                    if length<0: raise ValueError()
                except ValueError:
                    response=JSONResponse({"error":{"code":"VALIDATION_ERROR","message":"Invalid Content-Length"}},status_code=400)
                    return await response(scope,receive,timed_send)
                if length>max_body:
                    return await too_large()
            body=bytearray()
            while True:
                message=await receive()
                if message["type"]=="http.disconnect":
                    return
                chunk=message.get("body",b"")
                if len(body)+len(chunk)>max_body:
                    return await too_large()
                body.extend(chunk)
                if not message.get("more_body",False):
                    break
            original_receive=receive
            sent=False
            async def replay():
                nonlocal sent
                if not sent:
                    sent=True
                    return {"type":"http.request","body":bytes(body),"more_body":False}
                return await original_receive()
            return await self.app(scope,replay,timed_send)
        return await self.app(scope,receive,timed_send)

app.add_middleware(RateLimitMiddleware)

def owned(o,a):
    if not o: fail(404,"NOT_FOUND","Order not found")
    if a["role"]!="admin" and a["id"] not in (o["customer_id"],o["restaurant_id"],o["rider_id"]):
        fail(403,"FORBIDDEN","Order belongs to another actor")
    return o

def actor_json(id,role,capacity):
    result={"id":id,"token":token(id,role),"role":role}
    if role=="rider": result["capacity"]=capacity
    return result

@app.get("/health")
def health(request:Request):
    with tx() as c:
        c.execute("SELECT 1")
        depth,due=c.execute("SELECT count(*),min(due) FROM jobs").fetchone()
    monitor=request.app.state.monitor.report(request.app.state.worker.is_alive())
    result={"status":"ok" if monitor["healthy"] else "degraded","queue_depth":depth,
            "oldest_overdue_seconds":round(max(0,now()-due),2) if due else 0,
            "dispatch_worker":monitor}
    return JSONResponse(result,status_code=200 if monitor["healthy"] else 503)

@app.post("/api/auth/register",status_code=201)
def register(body:Register):
    if body.role not in ("customer","restaurant","rider"):
        fail(403,"FORBIDDEN","Only customer, restaurant and rider self-registration permitted")
    ident=uid(); cap=body.capacity if body.role=="rider" else 0
    with tx(True) as c:
        if c.execute("SELECT 1 FROM actors WHERE name=?",(body.username,)).fetchone():
            fail(409,"USERNAME_EXISTS","Username already exists")
        p=body.location
        c.execute("INSERT INTO actors VALUES(?,?,?,?,?,?,?)",(ident,body.role,cap,body.username,password_hash(body.password),p.lat if p else None,p.lng if p else None))
    return actor_json(ident,body.role,cap)

@app.post("/api/auth/login")
def login(body:Login):
    with tx() as c:
        a=c.execute("SELECT * FROM actors WHERE name=?",(body.username,)).fetchone()
    if not a or not verify_password(body.password,a["password_hash"]):
        fail(401,"BAD_CREDENTIALS","Invalid credentials")
    return actor_json(a["id"],a["role"],a["capacity"])

@app.post("/api/eval/actors")
def eval_actors(body:Actors):
    if not config.ENABLE_EVAL: fail(404,"NOT_FOUND","Endpoint disabled")
    output={"riders":[],"restaurants":[],"customers":[]}
    with tx(True) as c:
        for role,n in (("rider",body.riders),("restaurant",body.restaurants),("customer",body.customers)):
            for i in range(n):
                ident=uid(); cap=body.rider_capacity if role=="rider" else 0
                c.execute("INSERT INTO actors(id,role,capacity,lat,lng) VALUES(?,?,?,?,?)",(ident,role,cap,body.near.lat,body.near.lng))
                if role=="rider":
                    put_location(c,ident,body.near.lat,body.near.lng,now())
                item=actor_json(ident,role,cap); item.pop("role")
                output[role+"s"].append(item)
    return output

@app.post("/api/orders",status_code=201)
async def create_order(request:Request,body:CreateOrder,a=Depends(current),key:str=Header(...,alias="Idempotency-Key")):
    require(a,"customer")
    if not key.strip() or len(key)>200: fail(422,"VALIDATION_ERROR","Invalid Idempotency-Key")
    digest=hashlib.sha256(body.model_dump_json().encode()).hexdigest()
    def process(c):
        existing=c.execute("SELECT * FROM orders WHERE customer_id=? AND idem_key=?",(a["id"],key)).fetchone()
        if existing:
            if existing["request_hash"]!=digest: fail(409,"IDEMPOTENCY_CONFLICT","Key already used for different request")
            return snapshot(c,existing)
        r=c.execute("SELECT * FROM actors WHERE id=? AND role='restaurant'",(body.restaurant_id,)).fetchone()
        if not r: fail(404,"NOT_FOUND","Restaurant not found")
        pickup=body.pickup or (Point(lat=r["lat"],lng=r["lng"]) if r["lat"] is not None else None)
        drop=body.delivery or (Point(lat=a["lat"],lng=a["lng"]) if a["lat"] is not None else None)
        if not pickup or not drop: fail(422,"VALIDATION_ERROR","Pickup and delivery coordinates required")
        total=body.total
        if total is None:
            try:
                values=[(float(i.get("price",i.get("unit_price"))),int(i.get("quantity",i.get("qty",1)))) for i in body.items]
                if any(p<=0 or q<=0 for p,q in values): raise ValueError()
                total=round(sum(p*q for p,q in values),2)
            except (TypeError,ValueError,OverflowError):
                fail(422,"VALIDATION_ERROR","Provide total or valid item prices and quantities")
        if not math.isfinite(total) or not 0<total<=1000000:
            fail(422,"VALIDATION_ERROR","Invalid total")
        oid=uid(); t=now()
        c.execute("""INSERT INTO orders(id,customer_id,restaurant_id,status,total,pickup_lat,pickup_lng,drop_lat,drop_lng,created,updated,items,idem_key,request_hash)
        VALUES(?,?,?,'PLACED',?,?,?,?,?,?,?,?,?,?)""",(oid,a["id"],r["id"],total,pickup.lat,pickup.lng,drop.lat,drop.lng,t,t,json.dumps(body.items),key,digest))
        emit(c,oid,"order_created")
        return snapshot(c,order(c,oid))
    return await request.app.state.writes.submit(process)


@app.get("/api/orders/{oid}")
def get_order(oid:str,a=Depends(current)):
    with tx() as c:
        return snapshot(c,owned(order(c,oid),a))

@app.post("/api/orders/{oid}/status")
async def change_status(request:Request,oid:str,body:Status,a=Depends(current)):
    target=body.status.upper()
    def process(c):
        o=owned(order(c,oid),a)
        roles={"ACCEPTED":("restaurant","admin"),"READY":("restaurant","admin"),"PICKED_UP":("rider","admin"),"DELIVERED":("rider","admin"),"CANCELLED":("customer","restaurant","admin")}
        if target not in roles: fail(422,"INVALID_STATUS","Unknown target status")
        require(a,*roles[target])
        if target in ("PICKED_UP","DELIVERED") and not o["rider_id"]: fail(409,"UNASSIGNED","Order has no rider")
        if target==o["status"]: return snapshot(c,o)
        legal={"PLACED":{"ACCEPTED","CANCELLED"},"ACCEPTED":{"READY","CANCELLED"},"READY":{"PICKED_UP","CANCELLED"},"PICKED_UP":{"DELIVERED"}}
        if target not in legal.get(o["status"],set()):
            fail(409,"ILLEGAL_TRANSITION",f"Cannot move from {o['status']} to {target}")
        if target=="ACCEPTED" and not o["paid"]: fail(409,"PAYMENT_REQUIRED","Payment not confirmed")
        t=now()
        c.execute("UPDATE orders SET status=?,updated=?,ready_at=CASE WHEN ?='READY' THEN ? ELSE ready_at END WHERE id=?",(target,t,target,t,oid))
        if target=="ACCEPTED": c.execute("UPDATE orders SET accepted_at=? WHERE id=?",(t,oid))
        if target=="READY": enqueue(c,oid,t)
        if target=="CANCELLED":
            c.execute("UPDATE offers SET state='CANCELLED' WHERE order_id=? AND state='PENDING'",(oid,))
            c.execute("DELETE FROM jobs WHERE order_id=?",(oid,))
        emit(c,oid,"status")
        return snapshot(c,order(c,oid))
    return await request.app.state.writes.submit(process)


@app.post("/api/riders/{rid}/location")
async def location(request:Request,rid:str,p:Point,a=Depends(current)):
    require(a,"rider","admin")
    if a["role"]!="admin" and a["id"]!=rid: fail(403,"FORBIDDEN","Not your rider")
    def process(c):
        if not c.execute("SELECT 1 FROM actors WHERE id=? AND role='rider'",(rid,)).fetchone(): fail(404,"NOT_FOUND","Rider not found")
        t=now(); operations.check_ping(c,rid,p,t); put_location(c,rid,p.lat,p.lng,t)
        for o in c.execute("SELECT id FROM orders WHERE rider_id=? AND status IN ('READY','PICKED_UP')",(rid,)).fetchall():
            emit(c,o["id"],"location")
        return {"id":rid,"lat":p.lat,"lng":p.lng,"online":True,"timestamp":t}
    return await request.app.state.writes.submit(process)


@app.get("/api/riders/{rid}/offers")
def offers(rid:str,a=Depends(current)):
    require(a,"rider","admin")
    if a["role"]!="admin" and a["id"]!=rid: fail(403,"FORBIDDEN","Not your rider")
    with tx() as c:
        rows=c.execute("SELECT id AS offer_id,order_id,expires AS expires_at FROM offers WHERE rider_id=? AND state='PENDING' AND expires>? ORDER BY created",(rid,now())).fetchall()
        return {"offers":[dict(r) for r in rows]}

@app.post("/api/riders/{rid}/offers/{offer_id}/accept")
async def accept_offer(request:Request,rid:str,offer_id:str,a=Depends(current)):
    require(a,"rider")
    if a["id"]!=rid: fail(403,"FORBIDDEN","Not your rider")
    def process(c):
        f=c.execute("SELECT * FROM offers WHERE id=? AND rider_id=?",(offer_id,rid)).fetchone()
        if not f: fail(404,"NOT_FOUND","Offer not found")
        o=order(c,f["order_id"])
        if f["state"]=="ACCEPTED" and o["rider_id"]==rid: return snapshot(c,o)
        t=now()
        if f["state"]!="PENDING" or f["expires"]<=t: fail(409,"OFFER_EXPIRED","Offer is no longer valid")
        if o["status"]!="READY" or o["rider_id"]: fail(409,"ORDER_UNAVAILABLE","Order cannot be assigned")
        loc=c.execute("SELECT seen FROM locations WHERE rider_id=?",(rid,)).fetchone()
        if not loc or t-loc["seen"]>=config.OFFLINE_TTL: fail(409,"RIDER_OFFLINE","Send a location ping first")
        if load(c,rid,t)>a["capacity"]: fail(409,"CAPACITY_EXCEEDED","Rider capacity reached")
        c.execute("UPDATE orders SET rider_id=?,assigned_at=?,updated=? WHERE id=? AND rider_id IS NULL",(rid,t,t,o["id"]))
        c.execute("UPDATE offers SET state='ACCEPTED' WHERE id=?",(offer_id,))
        c.execute("DELETE FROM jobs WHERE order_id=?",(o["id"],))
        emit(c,o["id"],"rider_assigned")
        return snapshot(c,order(c,o["id"]))
    return await request.app.state.writes.submit(process)


@app.post("/api/payments/webhook")
async def webhook(request:Request,signature:str=Header("",alias="X-Signature")):
    raw=await request.body()
    if len(raw)>65536: fail(413,"BODY_TOO_LARGE","Webhook body too large")
    try:
        fields=[part.strip().split("=",1) for part in signature.split(",")]
        parts=dict(fields)
        if len(fields)!=2 or set(parts)!={"t","v1"}: raise ValueError()
        timestamp=int(parts["t"]); provided=parts["v1"]
        if len(provided)!=64 or any(ch not in "0123456789abcdefABCDEF" for ch in provided): raise ValueError()
        provided=provided.lower()
    except (KeyError,ValueError): fail(401,"INVALID_SIGNATURE","Malformed signature")
    if abs(now()-timestamp)>300: fail(401,"STALE_SIGNATURE","Timestamp outside five-minute window")
    expected=hmac.new(config.WEBHOOK_SECRET.encode(),str(timestamp).encode()+b"."+raw,hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected,provided): fail(401,"INVALID_SIGNATURE","Signature verification failed")
    try:
        event=json.loads(raw); event_id=event["id"]; typ=event["type"]; data=event["data"]; oid=data["order_id"]; raw_amount=data["amount"]
        if isinstance(raw_amount,bool): raise ValueError()
        amount=float(raw_amount)
        if not isinstance(event_id,str) or not event_id or len(event_id)>200 or not isinstance(oid,str) or not oid or len(oid)>100 or not math.isfinite(amount) or amount<=0: raise ValueError()
    except (ValueError,KeyError,TypeError,OverflowError): fail(422,"INVALID_EVENT","Invalid webhook payload")
    if typ!="payment.succeeded": fail(422,"INVALID_EVENT","Unsupported event type")
    def process(c):
        if c.execute("SELECT 1 FROM payments WHERE id=?",(event_id,)).fetchone(): fail(409,"REPLAYED_EVENT","Event already processed")
        o=order(c,oid)
        if not o: fail(404,"NOT_FOUND","Order not found")
        if abs(amount-o["total"])>0.001: fail(409,"AMOUNT_MISMATCH","Payment amount differs from order total")
        if o["status"]=="CANCELLED": fail(409,"ORDER_CANCELLED","Order was cancelled")
        if o["paid"]: fail(409,"ALREADY_PAID","Order already paid")
        c.execute("INSERT INTO payments VALUES(?,?,?,?)",(event_id,oid,hashlib.sha256(raw).hexdigest(),now()))
        c.execute("UPDATE orders SET paid=1,updated=? WHERE id=?",(now(),oid))
        emit(c,oid,"payment")
        return {"received":True}
    return await request.app.state.writes.submit(process)

@app.get("/api/orders/{oid}/track")
async def track(oid:str,request:Request,a=Depends(current),last_id:str|None=Header(None,alias="Last-Event-ID")):
    require(a,"customer","admin")
    try:
        requested=int(last_id) if last_id else None
        if requested is not None and not 0<=requested<2**63:
            raise ValueError()
    except ValueError:
        fail(422,"INVALID_EVENT_ID","Last-Event-ID must be a nonnegative integer")
    def initial():
        with tx() as c:
            o=owned(order(c,oid),a)
            retained=requested is not None and c.execute(
                "SELECT 1 FROM events WHERE order_id=? AND seq=?",(oid,requested)).fetchone()
            latest=c.execute("SELECT coalesce(max(seq),0) FROM events WHERE order_id=?",(oid,)).fetchone()[0]
            return snapshot(c,o),requested if retained else latest,bool(retained)
    initial_state,seq,replaying=await asyncio.to_thread(initial)
    auth_exp=int(request.state.verified_auth_claims["exp"])
    def fetch(after):
        with tx() as c:
            return [dict(r) for r in c.execute("SELECT * FROM events WHERE order_id=? AND seq>? ORDER BY seq LIMIT 100",(oid,after))],snapshot(c,order(c,oid))
    async def stream():
        cursor=seq
        if not replaying:
            yield f"id: {cursor}\ndata: {json.dumps(dict(initial_state,event='snapshot'))}\n\n"
        last=initial_state
        heartbeat=time.monotonic()
        while now()<auth_exp and not await request.is_disconnected():
            events,state=await asyncio.to_thread(fetch,cursor)
            for e in events:
                cursor=e["seq"]
                payload=json.loads(e["payload"]); payload["event"]=e["kind"]
                yield f"id: {cursor}\ndata: {json.dumps(payload)}\n\n"
            if not events and state!=last:
                yield f"data: {json.dumps(dict(state,event='tracking_update'))}\n\n"
            last=state
            if time.monotonic()-heartbeat>=15:
                yield ": heartbeat\n\n"; heartbeat=time.monotonic()
            await asyncio.sleep(.5)
    return StreamingResponse(stream(),media_type="text/event-stream",headers={"Cache-Control":"no-cache","X-Accel-Buffering":"no"})

@app.post("/api/support/ask")
def ask(body:Ask,a=Depends(current)):
    with tx() as c:
        owned(order(c,body.order_id),a)
    selected,routing=model_router.select_tools(body.question)
    with tx(True) as c:
        owned(order(c,body.order_id),a)
        return support.answer(c,body.order_id,body,a["id"],selected,routing)

@app.get("/api/admin/delays")
def delays(a=Depends(current)):
    require(a,"admin")
    with tx() as c:
        return {"orders":[{"order_id":r["id"],"delay_reason":support.classify_delay(c,r["id"])} for r in c.execute("SELECT id FROM orders WHERE status NOT IN ('DELIVERED','CANCELLED')").fetchall()]}

@app.get("/",response_class=HTMLResponse,include_in_schema=False)
def home():
    from pathlib import Path
    return HTMLResponse(Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8"),
                        headers={"X-Content-Type-Options":"nosniff","X-Frame-Options":"DENY",
                                 "Referrer-Policy":"no-referrer","Cache-Control":"no-store"})

@app.get("/api/riders/{rid}/route")
def route(rid:str,a=Depends(current)):
    from .routes import plan
    require(a,"rider","admin")
    if a["role"]!="admin" and a["id"]!=rid:
        fail(403,"FORBIDDEN","Not your rider")
    with tx() as c:
        pos=c.execute("SELECT lat,lng FROM locations WHERE rider_id=?",(rid,)).fetchone()
        if not pos: fail(404,"NO_LOCATION","Send a location first")
        orders=c.execute("SELECT * FROM orders WHERE rider_id=? AND status IN ('READY','PICKED_UP') ORDER BY assigned_at",(rid,)).fetchall()
        return plan(tuple(pos),orders)

@app.get("/api/admin/support/logs")
def support_logs(a=Depends(current)):
    require(a,"admin")
    with tx() as c:
        rows=c.execute("""SELECT trace_id,language,intent,routing,calls,reason,created
            FROM support_log WHERE created>? ORDER BY created DESC LIMIT 100""",(now()-604800,))
        return {"logs":[dict(row,calls=json.loads(row["calls"])) for row in rows]}

@app.get("/api/admin/operations")
def operations_report(a=Depends(current)):
    require(a,"admin")
    with tx() as c:
        return operations.report(c,now())

@app.post("/api/orders/{oid}/release")
def release_delivery(oid:str,a=Depends(current)):
    require(a,"rider")
    with tx(True) as c:
        o=owned(order(c,oid),a)
        if not operations.release(c,o,now(),"RELEASED"):
            fail(409,"CUSTODY_LOCK","Only assigned orders before pickup can be released")
        return snapshot(c,order(c,oid))

from .api_docs import document
document(app)
