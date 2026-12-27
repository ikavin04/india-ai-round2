import atexit
import sqlite3
import threading
from contextlib import contextmanager, nullcontext
from pathlib import Path
from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS support_log (
 trace_id TEXT PRIMARY KEY, actor TEXT, oid TEXT, language TEXT, intent TEXT,
 routing TEXT, calls TEXT, reason TEXT, created REAL
);
CREATE INDEX IF NOT EXISTS support_context ON support_log(actor,oid,created DESC);
CREATE INDEX IF NOT EXISTS support_time ON support_log(created DESC);
CREATE TABLE IF NOT EXISTS actors (
 id TEXT PRIMARY KEY, role TEXT NOT NULL, capacity INTEGER NOT NULL DEFAULT 0,
 name TEXT, password_hash TEXT, lat REAL, lng REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS actor_name ON actors(name) WHERE name IS NOT NULL;
CREATE TABLE IF NOT EXISTS locations (
 rowid INTEGER PRIMARY KEY, rider_id TEXT UNIQUE NOT NULL REFERENCES actors(id),
 lat REAL NOT NULL, lng REAL NOT NULL, seen REAL NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS geo USING rtree(id,minlat,maxlat,minlng,maxlng);
CREATE TABLE IF NOT EXISTS orders (
 id TEXT PRIMARY KEY, customer_id TEXT NOT NULL REFERENCES actors(id),
 restaurant_id TEXT NOT NULL REFERENCES actors(id), status TEXT NOT NULL,
 total REAL NOT NULL, paid INTEGER NOT NULL DEFAULT 0, rider_id TEXT REFERENCES actors(id),
 pickup_lat REAL NOT NULL, pickup_lng REAL NOT NULL, drop_lat REAL NOT NULL, drop_lng REAL NOT NULL,
 created REAL NOT NULL, updated REAL NOT NULL, ready_at REAL, assigned_at REAL,
 items TEXT NOT NULL, idem_key TEXT NOT NULL, request_hash TEXT NOT NULL,
 UNIQUE(customer_id,idem_key)
);
CREATE INDEX IF NOT EXISTS order_rider ON orders(rider_id,status);
CREATE INDEX IF NOT EXISTS order_customer ON orders(customer_id);
CREATE TABLE IF NOT EXISTS offers (
 id TEXT PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id),
 rider_id TEXT NOT NULL REFERENCES actors(id), state TEXT NOT NULL,
 created REAL NOT NULL, expires REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_pending_offer ON offers(order_id) WHERE state='PENDING';
CREATE UNIQUE INDEX IF NOT EXISTS one_accepted_offer ON offers(order_id) WHERE state='ACCEPTED';
CREATE INDEX IF NOT EXISTS rider_offers ON offers(rider_id,state,expires);
CREATE INDEX IF NOT EXISTS offer_history ON offers(order_id,rider_id,created);
CREATE TABLE IF NOT EXISTS jobs (
 order_id TEXT PRIMARY KEY REFERENCES orders(id), due REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS jobs_due ON jobs(due);
CREATE TABLE IF NOT EXISTS payments (
 id TEXT PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id),
 digest TEXT NOT NULL, received REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
 seq INTEGER PRIMARY KEY AUTOINCREMENT, order_id TEXT NOT NULL, kind TEXT NOT NULL,
 payload TEXT NOT NULL, created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS order_events ON events(order_id,seq);
CREATE INDEX IF NOT EXISTS event_age ON events(created);
"""

def connect():
    # Connections are leased to exactly one transaction at a time. Allow
    # reuse/closure by another thread after the lease has been returned.
    c = sqlite3.connect(config.DB, timeout=15, isolation_level=None, check_same_thread=False)
    try:
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA busy_timeout=15000")
        c.execute("PRAGMA synchronous=" + config.DB_SYNC)
        return c
    except BaseException:
        c.close()
        raise

def init():
    Path(config.DB).parent.mkdir(parents=True, exist_ok=True)
    c=connect()
    try:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA)
        if "speed_kmh" not in {r["name"] for r in c.execute("PRAGMA table_info(locations)")}:
            c.execute("ALTER TABLE locations ADD COLUMN speed_kmh REAL")
        if "accepted_at" not in {r["name"] for r in c.execute("PRAGMA table_info(orders)")}:
            c.execute("ALTER TABLE orders ADD COLUMN accepted_at REAL")
        c.executescript("""
        CREATE INDEX IF NOT EXISTS recent_orders ON orders(created);
        CREATE INDEX IF NOT EXISTS kitchen_times ON orders(restaurant_id,ready_at);
        CREATE INDEX IF NOT EXISTS order_state ON orders(status,rider_id);
        CREATE TABLE IF NOT EXISTS reviews(rider_id TEXT,seen REAL,reason TEXT,distance_km REAL);
        CREATE INDEX IF NOT EXISTS review_time ON reviews(seen);
        """)
    finally:
        c.close()


# Bounded idle LIFO pool: retains hot page/statement caches without binding
# connections to threads whose lifetime is controlled by AnyIO or asyncio.
_writer = threading.Lock()
_pool_lock = threading.Lock()
_idle = []
_generation = 0
_MAX_IDLE = 64


def close_idle():
    """Close returned handles. In-flight leases close on return, not mid-use."""
    global _generation
    with _pool_lock:
        _generation += 1
        connections = [conn for _, conn in _idle]
        _idle.clear()
    for conn in connections:
        conn.close()


atexit.register(close_idle)


def _acquire():
    key = (config.DB, config.DB_SYNC)
    stale = []
    with _pool_lock:
        generation = _generation
        # When configuration changes, discard old database handles.
        for i in range(len(_idle)-1, -1, -1):
            if _idle[i][0] != key:
                stale.append(_idle.pop(i)[1])
        conn = _idle.pop()[1] if _idle else None
    for old in stale:
        old.close()
    return key, generation, conn if conn is not None else connect()


def _release(key, generation, conn, reusable):
    with _pool_lock:
        if reusable and generation == _generation and len(_idle) < _MAX_IDLE:
            _idle.append((key, conn))
            return
    conn.close()


@contextmanager
def tx(write=False):
    # SQLite still arbitrates cross-process writes via BEGIN IMMEDIATE.
    # Waiting writers do not consume connections until they own the lock.
    with _writer if write else nullcontext():
        key, generation, c = _acquire()
        reusable = False
        try:
            c.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield c
            c.commit()
            reusable = True
        except BaseException:
            c.rollback()
            reusable = True
            raise
        finally:
            _release(key, generation, c, reusable)
