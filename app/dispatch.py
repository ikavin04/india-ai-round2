import math, threading, logging
from collections import Counter
from .operations import zone
from .db import tx
from .domain import *
log=logging.getLogger(__name__)

def candidates(c,o,t,radius,slots):
    lat,lng=o["pickup_lat"],o["pickup_lng"]
    dy=radius/110.5
    dx=radius/max(1,111*math.cos(math.radians(lat)))
    rows=c.execute("""SELECT l.*,a.capacity FROM geo g JOIN locations l ON l.rowid=g.id
      JOIN actors a ON a.id=l.rider_id WHERE g.maxlat>=? AND g.minlat<=? AND
      g.maxlng>=? AND g.minlng<=? AND l.seen>?""",
      (lat-dy,lat+dy,lng-dx,lng+dx,t-config.OFFLINE_TTL)).fetchall()
    excluded={x[0] for x in c.execute(
        "SELECT rider_id FROM offers WHERE order_id=? AND created>?",(o["id"],t-90))}
    nearby=sorted((km(lat,lng,r["lat"],r["lng"]),r["rider_id"],r["capacity"])
                  for r in rows if slots.get(r["rider_id"],0)>0 and r["rider_id"] not in excluded)
    for distance,rid,capacity in nearby:
        if distance>radius:
            break
        active=c.execute("SELECT * FROM orders WHERE rider_id=? AND status IN ('READY','PICKED_UP')",(rid,)).fetchall()
        pending=c.execute("""SELECT o.* FROM offers f JOIN orders o ON o.id=f.order_id
            WHERE f.rider_id=? AND f.state='PENDING' AND f.expires>?""",(rid,t)).fetchall()
        active=list(active)+list(pending)
        # Prefer route-compatible batching: nearby pickups and destinations.
        if any(km(lat,lng,x["pickup_lat"],x["pickup_lng"])>1.5 or
               km(o["drop_lat"],o["drop_lng"],x["drop_lat"],x["drop_lng"])>3 for x in active):
            continue
        if len(active)==1:
            from .routes import plan
            start=next((r["lat"],r["lng"]) for r in rows if r["rider_id"]==rid)
            direct=plan(start,active)["distance_km"]
            combined=plan(start,active+[o])["distance_km"]
            if combined-direct>3:
                continue
        return [(distance,rid)]
    return []

def tick():
    # Idle polling should never contend with GPS or order writers.
    with tx() as c:
        if not c.execute("SELECT 1 FROM jobs WHERE due<=? LIMIT 1",(now(),)).fetchone():
            return
    with tx(True) as c:
        t=now()
        due=c.execute("SELECT order_id FROM jobs WHERE due<=? ORDER BY due LIMIT 24",(t,)).fetchall()
        if not due: return
        demand=Counter(zone(*row) for row in c.execute("""SELECT o.pickup_lat,o.pickup_lng FROM jobs j JOIN orders o ON o.id=j.order_id WHERE NOT EXISTS
            (SELECT 1 FROM offers f WHERE f.order_id=j.order_id AND f.state='PENDING' AND f.expires>?)""",(t,)))
        online=c.execute("""WITH current_load AS (
            SELECT rider_id,COUNT(*) n FROM orders
            WHERE rider_id IS NOT NULL AND status IN ('READY','PICKED_UP') GROUP BY rider_id
        ), reserved AS (
            SELECT rider_id,COUNT(*) n FROM offers
            WHERE state='PENDING' AND expires>? GROUP BY rider_id
        )
        SELECT l.rider_id,l.lat,l.lng,MAX(0,a.capacity-COALESCE(cl.n,0)-COALESCE(r.n,0)) free
        FROM locations l JOIN actors a ON a.id=l.rider_id
        LEFT JOIN current_load cl ON cl.rider_id=l.rider_id
        LEFT JOIN reserved r ON r.rider_id=l.rider_id
        WHERE l.seen>?""",(t,t-config.OFFLINE_TTL)).fetchall()
        slots={r["rider_id"]:r["free"] for r in online}
        supply=sum(slots.values())
        radii={}
        for job in due:
            oid=job[0]
            o=order(c,oid)
            if not o or o["status"]!="READY" or o["rider_id"]:
                c.execute("DELETE FROM jobs WHERE order_id=?",(oid,))
                continue
            pending=c.execute("SELECT * FROM offers WHERE order_id=? AND state='PENDING'",(oid,)).fetchone()
            if pending and pending["expires"]>t:
                enqueue(c,oid,pending["expires"])
                continue
            if pending:
                c.execute("UPDATE offers SET state='EXPIRED' WHERE id=?",(pending["id"],))
                emit(c,oid,"offer_expired")
            point=(o["pickup_lat"],o["pickup_lng"])
            if point not in radii:
                # Freeze supply per tick. Distant riders cannot suppress a local surge.
                wide=max(config.RADIUS,config.SURGE_RADIUS)
                waiting=demand[zone(*point)]
                radius=config.RADIUS
                if waiting>=2:
                    nearby=sum(r["free"] for r in online if r["free"] and
                               km(*point,r["lat"],r["lng"])<=wide)
                    if waiting>nearby:
                        radius=wide
                radii[point]=radius
            radius=radii[point]
            riders=candidates(c,o,t,radius,slots) if supply else []
            if not riders:
                enqueue(c,oid,t+2)
                continue
            rider=riders[0][1]
            slots[rider]-=1
            supply-=1
            t_offer=now()
            c.execute("INSERT INTO offers VALUES(?,?,?,'PENDING',?,?)",(uid(),oid,rider,t_offer,t_offer+config.OFFER_TTL))
            enqueue(c,oid,t_offer+config.OFFER_TTL)
            emit(c,oid,"offer_created")

class Monitor:
    def __init__(self):
        self.last_success=None
        self.failures=0

    def report(self,alive):
        age=None if self.last_success is None else time.monotonic()-self.last_success
        ok=alive and age is not None and age<10
        return {"healthy":ok,"alive":alive,"heartbeat_seconds_ago":round(age,3) if age is not None else None,
                "consecutive_errors":self.failures}

def run(stop:threading.Event,monitor=None):
    monitor=monitor or Monitor()
    from .operations import recover, prune_events
    next_cleanup=0
    next_check=0
    while not stop.is_set():
        try:
            if now()>=next_check:
                with tx(True) as c:
                    recover(c,now())
                next_check=now()+5
            tick()
            if now()>=next_cleanup:
                with tx(True) as c:
                    deleted=prune_events(c,now())
                next_cleanup=now()+(1 if deleted==1000 else 30)
            monitor.last_success=time.monotonic()
            monitor.failures=0
        except Exception:
            monitor.failures+=1
            log.exception("Dispatch tick failed; durable job will retry")
        stop.wait(.1)
