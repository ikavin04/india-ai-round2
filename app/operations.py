"""Operational estimates and recovery. All mutation helpers use the caller's transaction."""
from collections import defaultdict
from statistics import median
from math import floor, ceil
from .domain import km, emit, enqueue, load
from .config import OFFLINE_TTL

def release(c,o,t,reason):
    oid=o["id"]
    if o["status"]!="READY" or not o["rider_id"]:
        return False
    c.execute("UPDATE offers SET state=?,created=? WHERE order_id=? AND state='ACCEPTED'",
              (reason,t,oid))
    c.execute("UPDATE orders SET rider_id=NULL,assigned_at=NULL,updated=? WHERE id=?",(t,oid))
    enqueue(c,oid,t)
    emit(c,oid,"reassigning")
    return True

def recover(c,t):
    notify(c,t)
    stale=c.execute("""SELECT o.* FROM orders o LEFT JOIN locations l ON l.rider_id=o.rider_id
        WHERE o.status='READY' AND o.rider_id IS NOT NULL AND
        (l.seen IS NULL OR l.seen<=?) LIMIT 50""",(t-OFFLINE_TTL,)).fetchall()
    for o in stale:
        release(c,o,t,"OFFLINE")
    c.execute("""INSERT OR IGNORE INTO jobs SELECT id,? FROM orders
        WHERE status='READY' AND rider_id IS NULL""",(t,))
    c.execute("""UPDATE jobs SET due=? WHERE order_id IN
        (SELECT f.order_id FROM offers f JOIN locations l ON l.rider_id=f.rider_id
         WHERE f.state='PENDING' AND l.seen<=?)""",(t,t-OFFLINE_TTL))
    c.execute("""UPDATE offers SET state='OFFLINE' WHERE state='PENDING'
        AND rider_id IN (SELECT rider_id FROM locations WHERE seen<=?)""",(t-OFFLINE_TTL,))

def check_ping(c,rid,p,t):
    last=c.execute("SELECT * FROM locations WHERE rider_id=?",(rid,)).fetchone()
    if last and 3<=t-last["seen"]<=60:
        distance=km(last["lat"],last["lng"],p.lat,p.lng)
        if distance>0.5 and distance*3600/(t-last["seen"])>150:
            c.execute("INSERT INTO reviews VALUES(?,?,?,?)",(rid,t,"GPS_JUMP",round(distance,2)))

def zone(lat,lng):
    return f"{floor(lat*50)},{floor(lng*50)}"

def forecast(c,t):
    counts=defaultdict(lambda:[0,0,0,0])
    free=defaultdict(int)
    for o in c.execute("SELECT pickup_lat,pickup_lng,created FROM orders WHERE created>? AND created<=? AND paid=1 AND status!='CANCELLED'",(t-3600,t)):
        counts[zone(o[0],o[1])][int((t-o[2])/900)]+=1
    for r in c.execute("SELECT l.*,a.capacity FROM locations l JOIN actors a ON a.id=l.rider_id WHERE seen>?",(t-OFFLINE_TTL,)):
        free[zone(r["lat"],r["lng"])]+=max(0,r["capacity"]-load(c,r["rider_id"],t))
    result=[]
    for key,bins in counts.items():
        expected=ceil(sum((4-i)*n for i,n in enumerate(bins))/10)
        result.append(dict(zone=key,recent_counts=bins,expected_next_15m=expected,
                           free_slots=free[key],slot_gap=max(0,expected-free[key])))
    return sorted(result,key=lambda x:-x["slot_gap"])

def report(c,t):
    alerts=[]
    kitchens={}
    for o in c.execute("""SELECT o.*,l.seen FROM orders o LEFT JOIN locations l ON l.rider_id=o.rider_id
        WHERE o.status IN ('PLACED','ACCEPTED','READY','PICKED_UP')"""):
        status=o["status"]
        age=t-o["updated"]
        def flag(reason,action):
            alerts.append(dict(order_id=o["id"],reason=reason,action=action))
        if status=="ACCEPTED":
            rid=o["restaurant_id"]
            if rid not in kitchens:
                samples=[x[0] for x in c.execute("""SELECT ready_at-accepted_at FROM orders
                    WHERE restaurant_id=? AND ready_at>accepted_at ORDER BY ready_at DESC LIMIT 30""",(rid,))]
                kitchens[rid]=dict(active=0,samples=len(samples),prep_seconds=round(median(samples)) if samples else 900)
            k=kitchens[rid]
            k["active"]+=1
            remaining=k["prep_seconds"]-age
            if remaining<0:
                flag("PREP_OVERRUN","Request a kitchen update")
            elif remaining<=180:
                flag("READY_SOON","Check nearby rider availability before READY")
        elif status=="PLACED" and age>600:
            flag("RESTAURANT_REVIEW" if o["paid"] else "PAYMENT_PENDING","Verify restaurant response" if o["paid"] else "Check payment provider before retrying")
        elif o["rider_id"] and (not o["seen"] or t-o["seen"]>=60):
            flag("OFFLINE_AFTER_PICKUP" if status=="PICKED_UP" else "OFFLINE","Contact rider and confirm custody")
        elif status=="READY" and not o["rider_id"] and t-o["ready_at"]>30:
            flag("WAITING","Check local supply")
        elif status=="PICKED_UP" and age>1800:
            flag("LONG_TRIP","Confirm delivery progress")
    return dict(alerts=alerts,kitchens=kitchens,zones=forecast(c,t),
        reviews=[dict(r) for r in c.execute("SELECT * FROM reviews ORDER BY seen DESC LIMIT 50")])

def notify(c,t):
    for o in c.execute("""SELECT o.id,o.status FROM orders o LEFT JOIN locations l ON l.rider_id=o.rider_id
        WHERE ((o.status='ACCEPTED' AND o.updated<?) OR
        (o.status='READY' AND o.rider_id IS NULL AND o.ready_at<?) OR
        (o.status='PICKED_UP' AND l.seen<=?))
        AND NOT EXISTS(SELECT 1 FROM events e WHERE e.order_id=o.id AND e.kind='delay_alert' AND e.created>=o.updated)
        LIMIT 50""",(t-600,t-30,t-60)).fetchall():
        emit(c,o["id"],"delay_alert")

def prune_events(c,t):
    """Limit each write transaction, even when migrating a large backlog."""
    from .config import EVENT_RETENTION_HOURS
    cutoff=t-3600*EVENT_RETENTION_HOURS
    return c.execute("""DELETE FROM events WHERE seq IN
        (SELECT seq FROM events WHERE created<? ORDER BY created LIMIT 1000)""",
        (cutoff,)).rowcount
