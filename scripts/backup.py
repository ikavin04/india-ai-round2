"""Online SQLite backup. Never overwrite an existing database."""
import argparse
import os
from pathlib import Path
import sqlite3
from contextlib import closing

def backup(source, target):
    source=Path(source).resolve(strict=True)
    target=Path(target)
    os.close(os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600))
    try:
        with closing(sqlite3.connect(source.as_uri()+"?mode=ro",uri=True)) as src, closing(sqlite3.connect(target)) as dst:
            src.backup(dst,pages=128)
            if dst.execute("PRAGMA integrity_check").fetchall()!=[("ok",)] or dst.execute("PRAGMA foreign_key_check").fetchone():
                raise RuntimeError("Backup integrity check failed")
            return dst.execute("SELECT count(*) FROM orders").fetchone()[0]
    except BaseException:
        target.unlink(missing_ok=True)
        raise

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("target")
    parser.add_argument("--source",default=os.getenv("DB_PATH","data/tomato.db"))
    args=parser.parse_args()
    print("Verified SQLite copy, orders:",backup(args.source,args.target))
