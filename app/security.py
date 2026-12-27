import hashlib,hmac,secrets,time
import jwt
from fastapi import HTTPException, Request
from . import config
from .db import tx

def fail(status,code,message):
    raise HTTPException(status,detail={"code":code,"message":message})

def token(actor,role):
    return jwt.encode({"sub":actor,"role":role,"iat":int(time.time()),"exp":int(time.time())+86400*7},config.JWT_SECRET,algorithm="HS256")

def auth(request:Request):
    raw=request.headers.get("Authorization","")
    if not raw and request.url.path.endswith("/track"):
        raw="Bearer "+request.query_params.get("token","")
    if not raw.startswith("Bearer "):
        fail(401,"UNAUTHENTICATED","Bearer token required")
    claims=getattr(request.state,"verified_auth_claims",None)
    if claims is None:
        try:
            claims=jwt.decode(raw[7:],config.JWT_SECRET,algorithms=["HS256"],options={"require":["exp","sub","role"]})
        except jwt.PyJWTError:
            fail(401,"INVALID_TOKEN","Invalid or expired token")
    if int(claims["exp"])<=time.time():
        fail(401,"INVALID_TOKEN","Invalid or expired token")
    with tx() as c:
        row=c.execute("SELECT * FROM actors WHERE id=?",(claims["sub"],)).fetchone()
    if not row or row["role"]!=claims["role"]:
        fail(401,"INVALID_TOKEN","Unknown actor")
    request.state.verified_auth_claims=claims
    return dict(row)

def require(actor,*roles):
    if actor["role"] not in roles:
        fail(403,"FORBIDDEN","Role cannot perform this action")

def password_hash(password):
    salt=secrets.token_hex(16)
    return salt+":"+hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=16384,r=8,p=1).hex()

def verify_password(password,stored):
    if not stored: return False
    salt,digest=stored.split(":")
    actual=hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=16384,r=8,p=1).hex()
    return hmac.compare_digest(actual,digest)
