#!/bin/sh
# Start a local, insecure single-node CockroachDB for development and create the txn_patterns database.
# Insecure mode is for local development only.
set -e
STORE="${CRDB_STORE:-.crdb}"
if ! cockroach sql --insecure --host=localhost:26257 -e "SELECT 1" >/dev/null 2>&1; then
  cockroach start-single-node --insecure --store=path="$STORE" \
    --listen-addr=localhost:26257 --http-addr=localhost:8080 --background
fi
cockroach sql --insecure --host=localhost:26257 -e "CREATE DATABASE IF NOT EXISTS txn_patterns"
echo "export DATABASE_URL='postgresql://root@localhost:26257/txn_patterns?sslmode=disable'"
