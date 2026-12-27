from .domain import now
from . import config

def get_order_status(c, oid):
    from .domain import order,snapshot
    return snapshot(c,order(c,oid))

def classify_delay(c, oid):
    from .domain import order
    o=order(c,oid)
    age=now()-o["updated"]
    if o["status"] in ("DELIVERED","CANCELLED"):
        return "NONE"
    if not o["paid"]: return "PAYMENT_PENDING"
    if o["status"]=="PLACED" and age>600:
        return "RESTAURANT_REVIEW"
    if o["status"] in ("PLACED","ACCEPTED"):
        return "RESTAURANT_PREPARATION" if age>600 else "NO_CONFIRMED_DELAY"
    if o["status"]=="READY" and not o["rider_id"]:
        return "AWAITING_RIDER" if now()-(o["ready_at"] or o["updated"])>30 else "DISPATCH_IN_PROGRESS"
    r=c.execute("SELECT seen FROM locations WHERE rider_id=?",(o["rider_id"],)).fetchone()
    if not r or now()-r["seen"]>=config.OFFLINE_TTL: return "RIDER_LOCATION_STALE"
    return "NO_CONFIRMED_DELAY"

import json
from .domain import uid
from .language import preferences, render

def answer(c, oid, body, actor, selected, routing):
    t=now()
    past=c.execute("""SELECT language,intent FROM support_log
        WHERE actor=? AND oid=? AND created>? ORDER BY created DESC LIMIT 1""",
        (actor,oid,t-1800)).fetchone()
    language,intent=preferences(body.question,body.language,past)
    handlers={"get_order_status":get_order_status,"classify_delay":classify_delay}
    results={name:handlers[name](c,oid) for name in selected}
    s=results["get_order_status"]
    reason=results["classify_delay"]
    trace=uid()
    c.execute("DELETE FROM support_log WHERE created<?",(t-7*86400,))
    c.execute("INSERT INTO support_log VALUES(?,?,?,?,?,?,?,?,?)",
              (trace,actor,oid,language,intent,routing,json.dumps(selected),reason,t))
    return {"answer":render(s,reason,language,intent),"order_id":oid,"status":s["status"],
            "eta_seconds":s["eta_seconds"],"delay_reason":reason,"trace_id":trace,
            "language":language,"intent":intent,"follow_up":bool(past),"routing":routing,
            "tool_calls":[{"name":name,"arguments":{"order_id":oid},"result":results[name]} for name in selected]}
