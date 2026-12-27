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
    if o["status"] in ("PLACED","ACCEPTED"):
        return "RESTAURANT_PREPARATION" if age>600 else "NO_CONFIRMED_DELAY"
    if o["status"]=="READY" and not o["rider_id"]:
        return "AWAITING_RIDER" if now()-(o["ready_at"] or o["updated"])>30 else "DISPATCH_IN_PROGRESS"
    r=c.execute("SELECT seen FROM locations WHERE rider_id=?",(o["rider_id"],)).fetchone()
    if not r or now()-r["seen"]>=config.OFFLINE_TTL: return "RIDER_LOCATION_STALE"
    return "NO_CONFIRMED_DELAY"

def answer(c, oid, question, selected=("get_order_status","classify_delay"), routing="deterministic"):
    # A deterministic tool-calling support agent: never treats user text as data.
    handlers={"get_order_status":get_order_status,"classify_delay":classify_delay}
    results={name:handlers[name](c,oid) for name in selected}
    s=results["get_order_status"]; reason=results["classify_delay"]
    text=f"Order {oid} is {s['status'].replace('_',' ').lower()}."
    if s["eta_seconds"] is not None:
        text+=f" Estimated remaining time: about {round(s['eta_seconds']/60,1)} minutes."
    elif s["status"] not in ("CANCELLED","DELIVERED"):
        text+=" No reliable delivery ETA is available yet."
    explanations={
        "NONE":"The order is no longer active.",
        "PAYMENT_PENDING":"Payment is not confirmed.",
        "RESTAURANT_PREPARATION":"The restaurant has not marked the order ready.",
        "AWAITING_RIDER":"Dispatch has not yet assigned a rider.",
        "DISPATCH_IN_PROGRESS":"Dispatch is currently looking for a rider.",
        "RIDER_LOCATION_STALE":"The assigned rider has not sent a recent location ping.",
        "NO_CONFIRMED_DELAY":"No specific delay is confirmed by current order data."
    }
    text+=" "+explanations[reason]
    return {"answer":text,"order_id":oid,"status":s["status"],"eta_seconds":s["eta_seconds"],"delay_reason":reason,
            "routing":routing,"tool_calls":[{"name":name,"arguments":{"order_id":oid},"result":results[name]} for name in selected]}
