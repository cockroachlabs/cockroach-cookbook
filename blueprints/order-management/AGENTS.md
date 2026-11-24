# Working on order-management (for coding agents)

An order service on CockroachDB: the guide in `guide/`, a Python reference implementation in `reference/`
(psycopg 3), and a Node.js demo in `agent-demo/`. To build a service from this blueprint, follow `SKILL.md`.
To change the blueprint itself, follow these rules.

## Rules

- `reference/schema.sql` is the contract. A schema change goes into it, into `agent-demo/sql/schema.sql` if the
  demo uses that table, and into the guide pages that show the table, in the same change.
- Every handler runs in a `SERIALIZABLE` transaction with a bounded retry on SQLSTATE `40001`, and returns only
  after the commit. Keep network calls and other side effects outside the retried function.
- Reserve stock with a guarded `UPDATE` on `inventory.reserved` and check the row count. Never write the
  computed `available` column.
- Keep the business effect, its audit event and its outbox row in one transaction.
- Store money as `DECIMAL` with an explicit currency, never as a float.
- Check SQLSTATE codes, never message text.
- A new invariant needs a regression test in `reference/test_reference.py` and, if it spans tables, a query in
  `reference/verification.sql` that returns zero rows when it holds.
- `reference/test_reference.py` truncates every order table, and the demo resets its SKUs' stock: point them only
  at a database created for the task. Never run `DROP` or `TRUNCATE` against a database you didn't create.

## Checks to run

From `reference/`, with `DATABASE_URL` set to a database that has `schema.sql` and `seed.sql` applied:

```sh
.venv/bin/python -m pytest test_reference.py -v
cockroach sql --url "$DATABASE_URL" -f verification.sql    # every query returns zero rows
```

From `agent-demo/`: `npm ci && node --check server.js`, then `npm start` and run the four scenarios.
