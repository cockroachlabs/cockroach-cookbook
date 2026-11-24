#!/bin/sh
# Copy an existing Miniflux database from PostgreSQL into CockroachDB with MOLT Fetch, then verify it.
# Drops and recreates DST_DB on the local CockroachDB node: point it only at a database for this move.
#   1. Create the schema on CockroachDB with the ported migrations (not MOLT's schema conversion),
#      so the target has the port's sequences, indexes and types.
#   2. Drop the target's foreign keys: MOLT loads tables in parallel, so children can arrive first.
#   3. Load the data with MOLT Fetch; schema_version has no primary key and is already at 135.
#      entries.document_vectors is left out (transforms.json) and rebuilt: the source's parser builds
#      different lexemes ("4.17.1" stays whole), so copied vectors wouldn't match the ported searches.
#   4. Add the foreign keys back, which checks every copied row against them.
#   5. Rebuild entries.document_vectors with the expression the port uses, in batches.
#   6. Move each sequence past the highest copied ID.
#   7. Compare every row on both sides with MOLT Verify (without document_vectors).
set -eu
cd "$(dirname "$0")"
# SRC is the PostgreSQL database to copy. DST_DB is created (or dropped and recreated) on CockroachDB.
SRC="${SRC:?set SRC to the source connection string, for example postgres://postgres@127.0.0.1:5432/miniflux}"
DST_DB="${DST_DB:-miniflux}"
DST="postgres://root@127.0.0.1:26257/$DST_DB?sslmode=disable"
SQL() { cockroach sql --insecure --host=127.0.0.1:26257 -d "$DST_DB" "$@"; }
MOLT="${MOLT:-molt}"
MINIFLUX_BIN="${MINIFLUX_BIN:-../miniflux/miniflux}"
FLAGS="--allow-tls-mode-disable --schema-filter ^public$ --table-exclusion-filter ^schema_version$ --transformations-file transforms.json"

echo "== 1. schema from the ported migrations"
cockroach sql --insecure --host=127.0.0.1:26257 -e "DROP DATABASE IF EXISTS $DST_DB CASCADE" -e "CREATE DATABASE $DST_DB" >/dev/null 2>&1
DATABASE_URL="$DST" "$MINIFLUX_BIN" -migrate 2>&1 | grep -c 'Running database migrations' >/dev/null
SQL -e "SELECT 'schema_version ' || version::string FROM schema_version" --format=raw 2>/dev/null | grep schema_version

echo "== 2. drop foreign keys"
SQL --format=raw -e "SELECT create_statement FROM [SHOW CREATE ALL TABLES]" 2>/dev/null | grep 'FOREIGN KEY' > fks.sql
sed -E 's/^ALTER TABLE ([^ ]+) ADD CONSTRAINT ([^ ]+) FOREIGN KEY.*/ALTER TABLE \1 DROP CONSTRAINT \2;/' fks.sql > drop-fks.sql
SQL -f drop-fks.sql >/dev/null 2>&1
echo "$(grep -c 'FOREIGN KEY' fks.sql) foreign keys saved to fks.sql and dropped"

echo "== 3. MOLT Fetch"
$MOLT fetch --source "$SRC" --target "$DST" $FLAGS --opt-out-telemetry --direct-copy --table-handling none --non-interactive --log-file fetch.log > fetch.out 2>&1 || { tail -3 fetch.out; exit 1; }
grep -o '"message":"[^"]*"' fetch.log | grep -E 'data import on target|summary' | head -3 || true

echo "== 4. add foreign keys back"
SQL -f fks.sql 2>&1 | grep -v -E '^(ALTER TABLE|NOTICE|If the statement)' || true
SQL --format=raw -e "SELECT count(*)::string || ' foreign keys in place' FROM information_schema.table_constraints WHERE constraint_type = 'FOREIGN KEY' AND table_name NOT LIKE '\\_molt\\_%'" 2>/dev/null | grep 'foreign keys'

echo "== 5. rebuild search vectors"
MAX=$(SQL --format=raw -e "SELECT COALESCE(max(id), 0) FROM entries" 2>/dev/null | grep -E '^[0-9]+$')
FROM=0
while [ "$FROM" -le "$MAX" ]; do
  SQL -e "UPDATE entries SET document_vectors = to_tsvector(left(title, 199999) || ' ' || left(COALESCE(content, ''), 499999)) WHERE id >= $FROM AND id < $FROM + 1000" >/dev/null 2>&1
  FROM=$((FROM + 1000))
done
SQL --format=raw -e "SELECT 'entries without a search vector: ' || count(*)::string FROM entries WHERE document_vectors IS NULL" 2>/dev/null | grep entries

echo "== 6. move sequences past the copied IDs"
SQL --format=tsv -e "SELECT table_name, regexp_extract(column_default, 'nextval\(''([^'']+)''') FROM information_schema.columns WHERE table_schema = 'public' AND column_default LIKE 'nextval(%'" 2>/dev/null | tail -n +2 |
while IFS="$(printf '\t')" read -r table seq; do
  SQL --format=raw -e "SELECT '$seq ' || setval('$seq', (SELECT COALESCE(max(id), 0) + 1 FROM $table), false)::string" 2>/dev/null | grep "$seq"
done

echo "== 7. MOLT Verify"
$MOLT verify --source "$SRC" --target "$DST" $FLAGS --log-file verify.log > verify.out 2>&1 || true
grep -o '"type":"summary".*' verify.log | sed -E 's/.*"table_name":"([^"]+)".*"num_truth_rows":([0-9]+).*"num_success":([0-9]+).*"num_conditional_success":([0-9]+).*"num_missing":([0-9]+).*"num_mismatch":([0-9]+).*"num_extraneous":([0-9]+).*/\1 source_rows=\2 match=\3 conditional=\4 missing=\5 mismatch=\6 extra=\7/' | sort
grep -c '"level":"error"' verify.log | sed 's/^/verify errors: /'
