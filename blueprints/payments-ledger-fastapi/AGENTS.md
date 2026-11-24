# Working on payments-ledger-fastapi (for coding agents)

A double-entry payments ledger: FastAPI, SQLAlchemy 2, `sqlalchemy-cockroachdb` and psycopg 3 on CockroachDB.
Run every command from this directory, inside the virtual environment (`.venv`).

## Rules that keep the money correct

- Every database operation runs through `ledger.db.transaction()`, which uses `run_transaction` from
  `sqlalchemy-cockroachdb` to retry on SQLSTATE `40001`. Never open a session and commit it yourself.
- The callback you pass to `transaction()` can run more than once. Put only database work in it: no
  HTTP calls, no messages, no writes to variables outside it. Don't call `commit()`, `rollback()` or
  `flush()` inside it.
- `transfer()` runs itself once more on SQLSTATE `40003` (result is ambiguous). That's only safe because
  it claims the idempotency key in the same transaction; keep it that way.
- `transfer()` locks both accounts with `SELECT ... FOR UPDATE` in id order before it reads or writes
  anything. Keep that step first; it's what keeps concurrent transfers from retrying.
- Never remove or loosen `accounts_no_overdraft` or the other CHECK constraints. The app's checks are
  for good error messages; the constraints are what make an overdraft impossible.
- Money is an integer count of minor units (`BIGINT`). Never use floats for amounts.
- The app connects as `ledger_app`, which can't update or delete transfers or entries. Don't grant it more.
  Fix a mistake with a new, reversing transfer, never by editing history.
- Map database errors by SQLSTATE and constraint name (`e.orig.sqlstate`, `e.orig.diag.constraint_name`),
  not by message text: CockroachDB's CHECK message shows the expression, not the name.

## Schema changes

- Change `ledger/models.py`, then add a migration in `migrations/versions/` (`alembic revision
  --autogenerate -m "..."`) and review it. Alembic doesn't wrap CockroachDB migrations in one
  transaction, so make each step safe to run again.
- `alembic check` must report no differences before you commit.
- Never run `alembic downgrade` or `DROP` against a database you didn't create for the task.

## Checks to run

```sh
alembic upgrade head
alembic check
pytest
```

The tests need a CockroachDB node (`sh scripts/local-db.sh`) and a `.env` copied from `.env.example`.
