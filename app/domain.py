import math, time, json, uuid
from . import config

ACTIVE = ("READY", "PICKED_UP")
TERMINAL = ("DELIVERED", "CANCELLED")

def uid():
    return str(uuid.uuid4())

def now():
    return time.time()

def km(a,b,c,d):
    p,q=math.radians(a),math.radians(c)
    x=math.sin((q-p)/2)**2+math.cos(p)*math.cos(q)*math.sin(math.radians(d-b)/2)**2
    return 6371*2*math.asin(math.sqrt(min(1,x)))

def put_location(c,rider,lat,lng,t):
    c.execute("""INSERT INTO locations(rider_id,lat,lng,seen) VALUES(?,?,?,?)
    ON CONFLICT(rider_id) DO UPDATE SET lat=excluded.lat,lng=excluded.lng,seen=excluded.seen""",(rider,lat,lng,t))
    row=c.execute("SELECT rowid FROM locations WHERE rider_id=?",(rider,)).fetchone()
    c.execute("INSERT OR REPLACE INTO geo VALUES(?,?,?,?,?)",(row[0],lat,lat,lng,lng))

def order(c, oid):
    return c.execute("SELECT * FROM orders WHERE id=?",(oid,)).fetchone()

def snapshot(c,o):
    location=None
    eta=None
    if o["rider_id"]:
        r=c.execute("SELECT * FROM locations WHERE rider_id=?",(o["rider_id"],)).fetchone()
        if r:
            online=now()-r["seen"]<config.OFFLINE_TTL
            location={"lat":r["lat"],"lng":r["lng"],"timestamp":r["seen"],"online":online}
            if online and o["status"] not in TERMINAL:
                if o["status"]=="PICKED_UP":
                    distance=km(r["lat"],r["lng"],o["drop_lat"],o["drop_lng"])
                    pickup=0
                else:
                    distance=km(r["lat"],r["lng"],o["pickup_lat"],o["pickup_lng"])+km(o["pickup_lat"],o["pickup_lng"],o["drop_lat"],o["drop_lng"])
                    pickup=120
                eta=max(30,round(distance/22*3600+pickup))
    if o["status"]=="DELIVERED":
        eta=0
    return {"id":o["id"],"status":o["status"],"total":o["total"],"paid":bool(o["paid"]),
            "payment_status":"SUCCEEDED" if o["paid"] else "PENDING","customer_id":o["customer_id"],
            "restaurant_id":o["restaurant_id"],"rider_id":o["rider_id"],"assigned_rider_id":o["rider_id"],
            "pickup":{"lat":o["pickup_lat"],"lng":o["pickup_lng"]},
            "delivery":{"lat":o["drop_lat"],"lng":o["drop_lng"]},
            "items":json.loads(o["items"]),"rider_location":location,"eta_seconds":eta,
            "created_at":o["created"],"updated_at":o["updated"]}

def emit(c,oid,kind):
    o=order(c,oid)
    c.execute("INSERT INTO events(order_id,kind,payload,created) VALUES(?,?,?,?)",
        (oid,kind,json.dumps(snapshot(c,o),separators=(",",":")),now()))

def enqueue(c,oid,due):
    c.execute("INSERT INTO jobs VALUES(?,?) ON CONFLICT(order_id) DO UPDATE SET due=excluded.due",(oid,due))

def load(c,rider,t):
    active=c.execute("SELECT count(*) FROM orders WHERE rider_id=? AND status IN ('READY','PICKED_UP')",(rider,)).fetchone()[0]
    reserved=c.execute("SELECT count(*) FROM offers WHERE rider_id=? AND state='PENDING' AND expires>?",(rider,t)).fetchone()[0]
    return active+reserved
