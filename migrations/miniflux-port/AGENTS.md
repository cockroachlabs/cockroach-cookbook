# Working on miniflux-port (for coding agents)

Miniflux 2.3.5 ported to CockroachDB as patches in `patches/`, applied by `scripts/get-miniflux.sh` to a
clone in `miniflux/` (on a `cockroachdb` branch, one commit per patch). Miniflux's source isn't in this
repository; change the patches, not files you copy out of `miniflux/`.

## Changing the patches

1. `sh scripts/get-miniflux.sh`, then work on the `cockroachdb` branch in `miniflux/`, one commit per change.
   Each commit message says what CockroachDB does differently, what changed, and what it costs.
2. Run the checks below.
3. Regenerate the patches from the clone: `git format-patch --no-signature --zero-commit -o ../patches 2.3.5..`
   after removing the old ones, and commit `patches/` with the README updated to match.

## Rules

- Keep every patch to one change, with a test or a measurement that shows why it's needed.
- Every SQL statement must run on CockroachDB. Don't add an engine switch or a second code path for another database.
- On CockroachDB the migrations up to v135 only run on a new, empty database, which is why some of them skip
  backfills and type conversions. A migration added after v135 runs on databases with data, so it must:
  - put a backfill (`UPDATE` of a new column) in the migration after the one that adds the column;
  - not change a column's type in a way that rewrites data; add a new column, backfill it in the next migration, then switch to it;
  - not create a partial index on a column added in the same migration;
  - not drop an index and create one with the same name, or on the same expression, in one migration;
  - not write to a table with a foreign key in the migration that creates it;
  - make one schema change when it changes an existing table (`CREATE TABLE` and `CREATE INDEX` are atomic in a
    transaction; most other schema changes in a multi-statement transaction can fail at `COMMIT` with `XXA00`
    after the other statements committed). On `XXA00`, stop and check the schema; don't rerun the migration blindly.
- Keep `SET LOCAL autocommit_before_ddl = false`, `create_table_with_schema_locked = false` and
  `serial_normalization = 'sql_sequence_cached'` at the start of every migration transaction. A new table
  whose IDs clients use as a cursor gets `ALTER SEQUENCE <table>_id_seq PER SESSION CACHE 1`, like `entries`.
- A multi-statement transaction that concurrent requests or workers can hit goes through `inRetryableTransaction`.
  It retries SQLSTATE `40001` only, and its function must be safe to run more than once: database work only,
  and set result variables inside it, not by appending to a slice outside it.
- Wrap errors with `%w` on any path a retry needs to see; check `*pq.Error` codes, never message text.
- Search goes through `searchTSQuery`, `searchCondition` and `searchRank`. Don't call `plainto_tsquery`,
  `websearch_to_tsquery` or `setweight`.
- Never run `DROP` against a database you didn't create for the task. `scripts/integration-test.sh` drops
  `miniflux_test`, `scripts/assess.sh` drops `miniflux_assess`, `scripts/refresh-load.sh` drops `miniflux_load`,
  and `molt/move.sh` drops `DST_DB`.

## Checks to run

From `miniflux/`, with the local node from `sh scripts/local-db.sh`:

```sh
gofmt -l internal && go vet ./internal/database/... ./internal/storage/...
go test ./...
sh ../scripts/integration-test.sh
```

Run `sh scripts/refresh-load.sh` (from the project directory) after a change to a transaction, and update
the numbers in the README.
