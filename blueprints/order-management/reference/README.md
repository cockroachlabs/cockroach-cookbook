# Order Management reference implementation (CockroachDB)

A small, runnable reference for an order-management service on CockroachDB. It
backs the companion documentation guide and demonstrates the correctness
patterns the guide describes: a single-counter stock reservation, serializable
transactions with a bounded retry loop, command idempotency, a payment inbox,
split shipments, inspected returns, and a transactional outbox.

## Scope

- CockroachDB v26.2.7+ (LTS).
- One merchant per database. USD only, with an explicit currency column.
- One full-capture payment attempt per order.
- All-or-nothing initial reservation (no partial holds).
- Split shipments and inspected returns.
- Unpaid whole-order cancellation.
- Single-counter reservation design: `inventory.on_hand` and `inventory.reserved`,
  with `available` computed as `on_hand - reserved`. This is NOT the stock-bucket
  design, and there is no bucket allocation or transfer here.
- Random UUID primary keys. DECIMAL money with an explicit currency.

Out of scope (explicit extensions, not implemented): accepted backorders, paid
partial cancellation, multi-attempt payments, partial capture, replacement
orders, and multiple stock locations.

## Files

| File | Purpose |
|------|---------|
| `schema.sql` | Canonical tables and constraints. |
| `seed.sql` | Minimal seed data (`SKU-HOT` with 1 unit, `SKU-1` with 100). |
| `reference.py` | Transaction handlers (psycopg 3). |
| `test_reference.py` | Executed regression scenarios (the acceptance criteria). |
| `verification.sql` | Cross-table accounting checks that must return zero rows. |
| `VALIDATION.md` | What was and was not verified. |
| `requirements.txt` | Python dependencies. |

## Prerequisites

- CockroachDB v26.2.7+ (LTS). A local single-node instance is fine for the tests.
- Python 3.10+.
- psycopg 3 (`psycopg[binary]`), installed from `requirements.txt`.

## Setup

1. Start a cluster (local, insecure, in-memory is enough for the tests):

   ```bash
   cockroach start-single-node --insecure --store=type=mem,size=1GiB \
     --listen-addr=localhost:26300 --http-addr=localhost:8095 --background
   ```

2. Create the database and apply the schema and seed:

   ```bash
   cockroach sql --insecure --host=localhost:26300 -e "CREATE DATABASE IF NOT EXISTS ordermgmt;"
   cockroach sql --insecure --host=localhost:26300 --database=ordermgmt -f schema.sql
   cockroach sql --insecure --host=localhost:26300 --database=ordermgmt -f seed.sql
   ```

3. Create a virtual environment and install dependencies:

   ```bash
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```

4. Point `DATABASE_URL` at the database:

   ```bash
   export DATABASE_URL="postgresql://root@localhost:26300/ordermgmt?sslmode=disable"
   ```

## Run the tests

Either runner works. Each test resets the working tables to the seed state first: it truncates every
order table, so point `DATABASE_URL` only at a database created for the tests, such as `ordermgmt` above.

```bash
.venv/bin/python -m pytest test_reference.py -v
# or
.venv/bin/python test_reference.py
```

## Run the accounting checks

Every query in `verification.sql` must return zero rows. Any row returned names
a violated invariant.

```bash
cockroach sql --insecure --host=localhost:26300 --database=ordermgmt -f verification.sql
```

## What the handlers enforce

- Stock: `0 <= reserved <= on_hand`; `available = on_hand - reserved` is a guarded
  computed column, so the counters can never represent an oversell.
- A capture allocates held stock (held to committed), shipment decrements both
  counters, expiry releases an unpaid hold once, and a resellable return restocks
  `on_hand` once.
- Idempotency: a matching successful command replay returns the committed response
  without repeating its effects; a changed payload under the same key is rejected.
- Money: refunds are bounded by the captured amount, and pending plus completed
  refunds cannot exceed it.
- Audit: the business effect, its per-order audit event, and the outbound outbox
  intent commit together.

See `VALIDATION.md` for the exact environment these files were executed against
and the recorded results.
