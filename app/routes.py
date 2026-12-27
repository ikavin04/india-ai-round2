from itertools import permutations
from .domain import km

def plan(start, orders):
    """Shortest feasible stop order for up to two deliveries."""
    stops=[]
    for o in orders:
        if o["status"]=="READY":
            stops.append((o["id"],"pickup",o["pickup_lat"],o["pickup_lng"]))
        stops.append((o["id"],"drop",o["drop_lat"],o["drop_lng"]))
    def legal(route):
        remaining={s[0] for s in route if s[1]=="pickup"}
        for oid,kind,*_ in route:
            if kind=="pickup":
                remaining.remove(oid)
            elif oid in remaining:
                return False
        return True
    def length(route):
        points=[start]+[s[2:] for s in route]
        return sum(km(*a,*b) for a,b in zip(points,points[1:]))
    options=permutations(stops) if len(orders)<=2 else [stops]
    best=min(filter(legal,options),key=length)
    return {"distance_km":round(length(best),4),"stops":[dict(order_id=i,action=k,lat=a,lng=b) for i,k,a,b in best]}

def arrival(c, rider, target):
    """Travel and service time through this customer's drop only."""
    point=(rider["lat"],rider["lng"])
    orders=c.execute("""SELECT * FROM orders WHERE rider_id=?
        AND status IN ('READY','PICKED_UP') ORDER BY assigned_at""",
        (rider["rider_id"],)).fetchall()
    elapsed=0
    for stop in plan(point,orders)["stops"]:
        destination=(stop["lat"],stop["lng"])
        elapsed+=3600*km(*point,*destination)/(rider["speed_kmh"] or 22)
        if stop["action"]=="drop" and stop["order_id"]==target:
            return max(30,round(elapsed))
        elapsed+=120 if stop["action"]=="pickup" else 45
        point=destination
    return None
