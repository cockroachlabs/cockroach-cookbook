#!/bin/sh
# Start 9 local nodes in three regions (us-east1, us-west1, europe-west1; three nodes each,
# no simulated latency) and create the app's databases, to see a region fail. For latency,
# use scripts/local-multi-region.sh instead. Needs the `cockroach` binary on your PATH.
# Insecure mode is for local development only.
#
#   sh scripts/local-regions.sh                 start it (or reuse a running one)
#   sh scripts/local-regions.sh stop-region R   stop the three nodes in region R
#   sh scripts/local-regions.sh stop            stop every node and delete the data
set -eu

DIR="${CRDB_REGIONS_DIR:-.cockroach-regions}"
PORT="${CRDB_REGIONS_PORT:-26557}"
HTTP_PORT="${CRDB_REGIONS_HTTP_PORT:-8580}"
REGIONS="us-east1 us-west1 europe-west1"

# Node n (1-9) listens on PORT + n - 1; nodes 1-3 are in us-east1, 4-6 in us-west1, 7-9 in europe-west1.
region_of() { echo "$REGIONS" | cut -d' ' -f$(( ($1 - 1) / 3 + 1 )); }

case "${1:-start}" in
stop)
  # The data is deleted anyway, so don't wait for the nodes to drain.
  for pid_file in "$DIR"/n*/cockroach.pid; do
    [ -f "$pid_file" ] || continue
    pid=$(cat "$pid_file")
    kill -9 "$pid" 2>/dev/null || true
    while kill -0 "$pid" 2>/dev/null; do sleep 0.2; done
  done
  rm -rf "$DIR"
  echo "nodes stopped, data deleted"
  exit 0
  ;;
stop-region)
  # SIGKILL, like a region outage: no draining, no handing leases over first.
  REGION="${2:?name a region: $REGIONS}"
  for n in 1 2 3 4 5 6 7 8 9; do
    pid_file="$DIR/n$n/cockroach.pid"
    if [ "$(region_of $n)" = "$REGION" ] && [ -f "$pid_file" ]; then
      pid=$(cat "$pid_file")
      kill -9 "$pid" 2>/dev/null || true
      while kill -0 "$pid" 2>/dev/null; do sleep 0.2; done
      rm -f "$pid_file"
      echo "killed node $n ($REGION, port $((PORT + n - 1)))"
    fi
  done
  exit 0
  ;;
start) ;;
*) echo "usage: $0 [start | stop-region REGION | stop]" >&2; exit 2 ;;
esac

JOIN="localhost:$PORT,localhost:$((PORT + 3)),localhost:$((PORT + 6))"
for n in 1 2 3 4 5 6 7 8 9; do
  if ! cockroach sql --insecure --host="localhost:$((PORT + n - 1))" -e "SELECT 1" >/dev/null 2>&1; then
    zone=$(echo "b c d" | cut -d' ' -f$(( (n - 1) % 3 + 1 )))
    mkdir -p "$DIR/n$n"
    cockroach start --insecure --store="path=$DIR/n$n" --background --pid-file="$DIR/n$n/cockroach.pid" \
      --listen-addr="localhost:$((PORT + n - 1))" --http-addr="localhost:$((HTTP_PORT + n - 1))" \
      --join="$JOIN" --locality="region=$(region_of $n),zone=$(region_of $n)-$zone" \
      --cache=64MiB --max-sql-memory=128MiB > "$DIR/n$n.log" 2>&1 &
  fi
done
# The first start of a new cluster waits for init; later starts find it initialized.
cockroach init --insecure --host="localhost:$PORT" >/dev/null 2>&1 || true
i=0
until cockroach sql --insecure --host="localhost:$PORT" -e "SELECT 1" >/dev/null 2>&1; do
  i=$((i + 1)); [ "$i" -gt 90 ] && { tail -20 "$DIR"/n1.log; exit 1; }; sleep 1
done
wait

cockroach sql --insecure --host="localhost:$PORT" \
  -e "CREATE DATABASE IF NOT EXISTS saas" \
  -e "CREATE DATABASE IF NOT EXISTS saas_shadow"

cat <<EOF
9 nodes are running (DB Console: http://localhost:$HTTP_PORT).
SQL ports by region: us-east1 $PORT-$((PORT + 2)), us-west1 $((PORT + 3))-$((PORT + 5)), europe-west1 $((PORT + 6))-$((PORT + 8)).
Put these in .env:
DIRECT_DATABASE_URL="postgresql://root@localhost:$PORT/saas?sslmode=disable"
DATABASE_URL="postgresql://saas_app@localhost:$PORT/saas?sslmode=disable"
SHADOW_DATABASE_URL="postgresql://root@localhost:$PORT/saas_shadow?sslmode=disable"
EOF
