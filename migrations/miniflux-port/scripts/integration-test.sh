#!/bin/sh
# Run Miniflux's API integration tests against CockroachDB: start the ported Miniflux on a fresh
# miniflux_test database, wait for it, run `go test ./internal/api`, then stop it.
# Drops and recreates miniflux_test, so point it only at a database created for testing.
set -eu
cd "$(dirname "$0")/../miniflux"
HOST="${CRDB_HOST:-127.0.0.1:26257}"
# CRDB_SQL runs SQL on the node, for example "docker exec crdb ./cockroach sql --insecure" in CI.
CRDB_SQL="${CRDB_SQL:-cockroach sql --insecure --host=$HOST}"
$CRDB_SQL -e "DROP DATABASE IF EXISTS miniflux_test CASCADE" -e "CREATE DATABASE miniflux_test" >/dev/null
go build -o miniflux-test-server .
DATABASE_URL="postgresql://root@$HOST/miniflux_test?sslmode=disable" \
DATABASE_MIN_CONNS=20 \
ADMIN_USERNAME=admin ADMIN_PASSWORD=test123 CREATE_ADMIN=1 RUN_MIGRATIONS=1 LOG_LEVEL=debug \
FETCHER_ALLOW_PRIVATE_NETWORKS=1 INTEGRATION_ALLOW_PRIVATE_NETWORKS=1 \
  ./miniflux-test-server > ../integration-test.log 2>&1 &
PID=$!
trap 'kill $PID 2>/dev/null' EXIT
i=0
until nc -z 127.0.0.1 8080 2>/dev/null; do
  i=$((i + 1)); [ "$i" -gt 120 ] && { tail -20 ../integration-test.log; exit 1; }
  sleep 1
done
TEST_MINIFLUX_BASE_URL=http://127.0.0.1:8080 TEST_MINIFLUX_ADMIN_USERNAME=admin TEST_MINIFLUX_ADMIN_PASSWORD=test123 \
  go test -count=1 ./internal/api
