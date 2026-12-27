"""Isolated HTTP load test. Signal the actual server to exit before deleting SQLite."""
import argparse
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

root=Path(__file__).resolve().parents[1]

def serve(folder):
    import socket
    import uvicorn
    sys.path.insert(0,str(root))
    server=uvicorn.Server(uvicorn.Config("app.main:app",access_log=False,timeout_keep_alive=15))
    def monitor():
        while not (folder/"stop").exists():
            time.sleep(.1)
        server.should_exit=True
    threading.Thread(target=monitor,daemon=True).start()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        (folder/"port").write_text(str(sock.getsockname()[1]))
        server.run(sockets=[sock])

def cleanup(folder):
    for delay in (.1,.2,.4,.8,1.6,2):
        try:
            shutil.rmtree(folder)
            return
        except FileNotFoundError:
            return
        except PermissionError:
            time.sleep(delay)
    print("Cleanup deferred. A process still holds",folder,file=sys.stderr)

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--transport",choices=["aiohttp","httpx"],default="aiohttp")
    p.add_argument("--orders",type=int,default=300)
    p.add_argument("--riders",type=int,default=100)
    p.add_argument("--timeout",type=int,default=120)
    p.add_argument("--poll-interval",type=float,default=1.5)
    a=p.parse_args()
    if min(a.orders,a.riders,a.timeout,a.poll_interval)<=0 or a.riders>500:
        p.error("Workload parameters must be positive and riders must not exceed 500")
    import httpx
    folder=Path(tempfile.mkdtemp(prefix="tomato-stress-"))
    env=dict(os.environ,DB_PATH=str(folder/"stress.db"),ENABLE_EVAL="true",
             WEBHOOK_SECRET=secrets.token_hex(32),JWT_SECRET=secrets.token_hex(32))
    print("HTTP transport="+a.transport,flush=True)
    print("SQLite WAL synchronous="+env.get("DB_SYNCHRONOUS","NORMAL").upper(),flush=True)
    server=subprocess.Popen([sys.executable,__file__,"serve",str(folder)],cwd=root,env=env)
    try:
        with httpx.Client(trust_env=False,timeout=1) as client:
            for _ in range(150):
                if server.poll() is not None:
                    raise RuntimeError("Test server stopped")
                try:
                    port=(folder/"port").read_text()
                    base="http://127.0.0.1:"+port
                    if port and client.get(base+"/health").status_code==200:
                        break
                except (FileNotFoundError,httpx.TransportError):
                    pass
                time.sleep(.2)
            else:
                raise RuntimeError("Test server did not start")
        return subprocess.call([sys.executable,"scripts/simulate.py","--base",base,
            "--orders",str(a.orders),"--riders",str(a.riders),"--timeout",str(a.timeout),
            "--poll-interval",str(a.poll_interval),"--transport",a.transport],cwd=root,env=env)
    finally:
        (folder/"stop").touch()
        try:
            server.wait(timeout=15)
        except subprocess.TimeoutExpired:
            print("Server still exiting. Retained",folder,file=sys.stderr)
        else:
            cleanup(folder)

if __name__=="__main__":
    if len(sys.argv)==3 and sys.argv[1]=="serve":
        serve(Path(sys.argv[2]))
    else:
        raise SystemExit(main())
