# Working on transaction-patterns (for coding agents)

The same on-call rule and retry loop in four languages (`python/`, `typescript/`, `go/`, `java/`), tested on
CockroachDB. Run each language's commands from its own directory, with `DATABASE_URL` set.

## Rules

- Keep the four languages in step. A change to the retry loop, `request_leave` or the scenarios goes into
  all four, with the same names, the same defaults and the same tests, and the demo output stays identical.
- The retry loop retries SQLSTATE `40001` only, and runs the whole function again in a new transaction
  at the same isolation level. Don't make it retry other errors: `40003` ("result is ambiguous") is only
  safe to retry for an idempotent transaction, and this one isn't.
- A function passed to the retry loop can run more than once. Put only database work in it: no HTTP calls,
  no messages, no changes to anything outside the database except a variable that counts attempts.
- Keep the backoff (exponential, with jitter, capped) and the retry limit. Never retry without a limit.
- At `READ COMMITTED`, a read that a write depends on needs `FOR UPDATE` (or `FOR SHARE`), with `ORDER BY`
  so concurrent requests lock rows in the same order.
- Check SQLSTATE codes, never message text.
- Keep `schema.sql` safe to run more than once (`IF NOT EXISTS`, `ON CONFLICT DO NOTHING`).
- Never run `DROP` against a database you didn't create for the task.

## Checks to run

| Directory | Checks |
|---|---|
| `python/` | `.venv/bin/pytest` |
| `typescript/` | `npm run typecheck && npm test` |
| `go/` | `gofmt -l . && go vet ./... && go test ./...` |
| `java/` | `mvn test` |

Run each against a local CockroachDB node (`sh scripts/local-db.sh`).
