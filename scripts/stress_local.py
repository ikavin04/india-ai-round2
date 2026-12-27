"""Run the full HTTP benchmark on a fresh, disposable localhost database."""
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
import httpx

root=Path(__file__).resolve().parents[1]

def main():
    with tempfile.TemporaryDirectory() as tmp:
        env=dict(os.environ,DB_PATH=str(Path(tmp)/"stress.db"),ENABLE_EVAL="true",
                 WEBHOOK_SECRET=secrets.token_hex(32),JWT_SECRET=secrets.token_hex(32))
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            port=str(sock.getsockname()[1])
        base="http://127.0.0.1:"+port
        server=subprocess.Popen([sys.executable,"-m","uvicorn","app.main:app","--port",port,
            "--no-access-log","--timeout-keep-alive","15"],cwd=root,env=env)
        try:
            with httpx.Client(trust_env=False,timeout=1) as client:
                for _ in range(100):
                    if server.poll() is not None:
                        raise RuntimeError("Test server stopped")
                    try:
                        if client.get(base+"/health").status_code==200:
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(.2)
                else:
                    raise RuntimeError("Test server did not start")
            return subprocess.call([sys.executable,"scripts/simulate.py","--base",base,
                "--orders","300","--riders","100","--timeout","120"],cwd=root,env=env)
        finally:
            server.terminate()
            server.wait()

if __name__=="__main__":
    raise SystemExit(main())
