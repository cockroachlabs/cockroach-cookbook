#!/bin/sh
# Start a local single-node CockroachDB for development and create the app's
# databases. Needs the `cockroach` binary on your PATH:
# https://docs.cockroachlabs.com/docs/stable/install-cockroachdb
# Insecure mode is for local development only; never use it for real data.
set -eu

STORE="${CRDB_STORE:-.cockroach-data}"
PORT="${CRDB_PORT:-26257}"
HTTP_PORT="${CRDB_HTTP_PORT:-8080}"

if ! cockroach sql --insecure --host="localhost:$PORT" -e "SELECT 1" >/dev/null 2>&1; then
  cockroach start-single-node --insecure --store="path=$STORE" \
    --listen-addr="localhost:$PORT" --http-addr="localhost:$HTTP_PORT" \
    --background --pid-file="$STORE/cockroach.pid"
fi

cockroach sql --insecure --host="localhost:$PORT" \
  -e "CREATE DATABASE IF NOT EXISTS saas" \
  -e "CREATE DATABASE IF NOT EXISTS saas_shadow"

cat <<EOF
CockroachDB is running on localhost:$PORT (DB Console: http://localhost:$HTTP_PORT).
Put these in .env:
DIRECT_DATABASE_URL="postgresql://root@localhost:$PORT/saas?sslmode=disable"
DATABASE_URL="postgresql://saas_app@localhost:$PORT/saas?sslmode=disable"
SHADOW_DATABASE_URL="postgresql://root@localhost:$PORT/saas_shadow?sslmode=disable"
EOF
