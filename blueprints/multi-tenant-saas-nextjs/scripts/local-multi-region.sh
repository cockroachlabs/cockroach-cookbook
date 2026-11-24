#!/bin/sh
# Start a local 9-node, 3-region cluster (cockroach demo --global) and create the app's
# databases. The regions are us-east1, us-west1 and europe-west1, three nodes each, with
# simulated cross-region latency. It runs in memory: stopping it deletes the data.
# Needs the `cockroach` binary on your PATH. Insecure mode is for local development only.
#
#   sh scripts/local-multi-region.sh          start it (or reuse a running one)
#   sh scripts/local-multi-region.sh stop     stop it
#   echo '\demo shutdown 1' > .cockroach-demo/in    send a \demo command (shut down node 1)
set -eu

DIR="${CRDB_DEMO_DIR:-.cockroach-demo}"
PORT="${CRDB_DEMO_PORT:-26357}"
HTTP_PORT="${CRDB_DEMO_HTTP_PORT:-8380}"

if [ "${1:-}" = "stop" ]; then
  [ -f "$DIR/pid" ] && kill "$(cat "$DIR/pid")" 2>/dev/null || true
  [ -f "$DIR/keepalive.pid" ] && kill "$(cat "$DIR/keepalive.pid")" 2>/dev/null || true
  rm -rf "$DIR"
  echo "demo cluster stopped"
  exit 0
fi

if ! cockroach sql --insecure --host="localhost:$PORT" -e "SELECT 1" >/dev/null 2>&1; then
  rm -rf "$DIR" && mkdir -p "$DIR" && mkfifo "$DIR/in"
  # The demo shell exits when its input closes: hold the pipe open, and write \demo commands to it.
  sleep 2147483647 > "$DIR/in" 2>/dev/null &
  echo $! > "$DIR/keepalive.pid"
  cockroach demo --global --nodes 9 --insecure --no-example-database \
    --sql-port "$PORT" --http-port "$HTTP_PORT" --listening-url-file "$DIR/url" \
    < "$DIR/in" > "$DIR/demo.log" 2>&1 &
  echo $! > "$DIR/pid"
  i=0
  until [ -s "$DIR/url" ]; do
    i=$((i + 1)); [ "$i" -gt 90 ] && { cat "$DIR/demo.log"; exit 1; }; sleep 1
  done
fi

cockroach sql --insecure --host="localhost:$PORT" \
  -e "CREATE DATABASE IF NOT EXISTS saas" \
  -e "CREATE DATABASE IF NOT EXISTS saas_shadow"

# Node n listens on PORT + n - 1: nodes 1-3 are in us-east1, 4-6 in us-west1, 7-9 in europe-west1.
cat <<EOF
A 9-node demo cluster is running (DB Console: http://localhost:$HTTP_PORT).
SQL ports by region: us-east1 $PORT, us-west1 $((PORT + 3)), europe-west1 $((PORT + 6)).
Put these in .env (the app talks to us-east1; change the port to move it):
DIRECT_DATABASE_URL="postgresql://root@localhost:$PORT/saas?sslmode=disable"
DATABASE_URL="postgresql://saas_app@localhost:$PORT/saas?sslmode=disable"
SHADOW_DATABASE_URL="postgresql://root@localhost:$PORT/saas_shadow?sslmode=disable"
EOF
