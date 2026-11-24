#!/bin/sh
# Measure transaction retries under concurrent feed refreshes: start the ported Miniflux on a fresh
# miniflux_load database, run scripts/refresh-load.py against it, and count the retries it logged.
# Needs the local node from scripts/local-db.sh (its DB Console on :8089 supplies the restart metrics).
# Drops and recreates miniflux_load.
set -eu
cd "$(dirname "$0")/.."
cockroach sql --insecure --host=127.0.0.1:26257 -e "DROP DATABASE IF EXISTS miniflux_load CASCADE" -e "CREATE DATABASE miniflux_load" >/dev/null
(cd miniflux && go build -o miniflux .)
DATABASE_URL='postgresql://root@127.0.0.1:26257/miniflux_load?sslmode=disable' DATABASE_MIN_CONNS=20 \
ADMIN_USERNAME=admin ADMIN_PASSWORD=test123 CREATE_ADMIN=1 RUN_MIGRATIONS=1 LOG_LEVEL=debug \
FETCHER_ALLOW_PRIVATE_NETWORKS=1 POLLING_FREQUENCY=1440 \
  ./miniflux/miniflux > refresh-load.log 2>&1 &
PID=$!
trap 'kill $PID 2>/dev/null' EXIT
until nc -z 127.0.0.1 8080 2>/dev/null; do sleep 1; done
python3 -I scripts/refresh-load.py
echo "retries logged: $(grep -c 'Retrying transaction' refresh-load.log)"
grep -o 'Retrying transaction" attempt=[0-9]' refresh-load.log | sort | uniq -c || true
