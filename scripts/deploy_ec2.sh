#!/usr/bin/env bash
# Existing single-container EC2 install with Caddy on the host.
set -euo pipefail
cd "$(dirname "$0")/.."
test -s .env
stamp=$(date -u +%Y%m%dT%H%M%SZ)
image="tomato-live:$(git rev-parse --short HEAD)"
old="tomato-previous-$stamp"
d(){ sudo docker "$@"; }
test "$(d inspect -f '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' tomato-live)" = tomato-data
test "$(d exec tomato-live printenv DB_PATH)" = /data/tomato.db
d build -t "$image" .
d run --rm --network none -v tomato-data:/data "$image" python scripts/backup.py "/data/predeploy-$stamp.db"
d stop -t 30 tomato-live
if ! d rename tomato-live "$old"; then d start tomato-live; exit 1; fi
rollback(){
  trap - ERR INT TERM
  d rm -f tomato-live || true
  d rename "$old" tomato-live
  d start tomato-live
  echo "Rolled back application image" >&2
  exit 1
}
trap rollback ERR INT TERM
d run -d --name tomato-live --restart unless-stopped --env-file .env -p 127.0.0.1:8000:8000 -v tomato-data:/data "$image"
for attempt in {1..40}; do
  if curl --max-time 3 -fsS http://127.0.0.1:8000/health | grep -q '"dispatch_worker"'; then
    trap - ERR INT TERM
    curl -fsS http://127.0.0.1:8000/health
    echo " Previous container: $old. Backup: /data/predeploy-$stamp.db"
    exit 0
  fi
  sleep 1
done
rollback
