import os

DB = os.getenv("DB_PATH", "data/tomato.db")
JWT_SECRET = os.getenv("JWT_SECRET", "")
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "")
ENABLE_EVAL = os.getenv("ENABLE_EVAL", "false").lower() in {"true", "1", "yes"}
RADIUS = float(os.getenv("DISPATCH_RADIUS_KM", "5"))
SURGE_RADIUS = float(os.getenv("SURGE_RADIUS_KM", "8"))
OFFER_TTL = 30
OFFLINE_TTL = 60

# NORMAL WAL avoids one disk flush per transaction. FULL is available where
# acknowledged writes must survive sudden power loss.
DB_SYNC = os.getenv("DB_SYNCHRONOUS", "NORMAL").upper()
if DB_SYNC not in ("NORMAL", "FULL"):
    raise ValueError("DB_SYNCHRONOUS must be NORMAL or FULL")

EVENT_RETENTION_HOURS=max(1,int(os.getenv("EVENT_RETENTION_HOURS","24")))
