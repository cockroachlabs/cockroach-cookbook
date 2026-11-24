#!/bin/sh
# Start a local, insecure single-node CockroachDB for development and create the miniflux database.
# Insecure mode is for local development only. The DB Console is on :8089 because Miniflux uses :8080.
set -e
STORE="${CRDB_STORE:-.crdb}"
if ! cockroach sql --insecure --host=localhost:26257 -e "SELECT 1" >/dev/null 2>&1; then
  cockroach start-single-node --insecure --store=path="$STORE" \
    --listen-addr=localhost:26257 --http-addr=localhost:8089 --background
fi
cockroach sql --insecure --host=localhost:26257 -e "CREATE DATABASE IF NOT EXISTS miniflux"
echo "DATABASE_URL=postgresql://root@127.0.0.1:26257/miniflux?sslmode=disable"
