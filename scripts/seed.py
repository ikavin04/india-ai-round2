"""Create demo roles with credentials supplied by the operator (no committed password)."""
import argparse, os
from app.db import init,tx
from app.domain import uid
from app.security import password_hash

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--name",required=True)
    p.add_argument("--role",choices=["customer","restaurant","rider","admin"],required=True)
    p.add_argument("--lat",type=float,default=11.0168)
    p.add_argument("--lng",type=float,default=76.9558)
    a=p.parse_args()
    password=os.environ["DEMO_PASSWORD"]
    init()
    with tx(True) as c:
        c.execute("INSERT INTO actors VALUES(?,?,?,?,?,?,?)",(uid(),a.role,2 if a.role=="rider" else 0,a.name,password_hash(password),a.lat,a.lng))
    print("Created",a.name,a.role)
if __name__=="__main__":main()
