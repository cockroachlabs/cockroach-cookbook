# Validation record

This file records exactly what was executed and what was not. It does not claim
any check that was not run.

## Environment (executed)

- CockroachDB: `CockroachDB CCL v26.2.8` (aarch64-apple-darwin), local
  single-node, in-memory store, insecure, on `localhost:26300`. This satisfies
  the v26.2.7+ (LTS) target.
- Python: 3.12.
- psycopg: 3.3.8 (`psycopg[binary]`).
- Database: `ordermgmt`.
- `DATABASE_URL="postgresql://root@localhost:26300/ordermgmt?sslmode=disable"`.

## What was verified (executed, with results)

1. `schema.sql` applied cleanly against an empty database. All tables created,
   including the `available INT AS (on_hand - reserved) STORED` computed column
   with its `CHECK (available >= 0)` guard.

2. `seed.sql` applied cleanly. Inventory after seed:
   `SKU-HOT (on_hand=1, reserved=0)`, `SKU-1 (on_hand=100, reserved=0)`.

3. The full regression suite in `test_reference.py` passed, both via
   `python test_reference.py` and `python -m pytest test_reference.py`:

   - `12 passed`.

   The scenarios covered:
   - `test_concurrent_single_unit`: 50 concurrent buyers for 1 unit of `SKU-HOT`
     produced exactly 1 success and 49 out_of_stock rejections; the counter
     agreed afterward (`on_hand=1, reserved=1, available=0`).
   - `test_idempotent_create_and_conflict`: two concurrent identical command keys
     produced one order and the same response; a changed payload under the same
     key raised `IdempotencyConflict`.
   - `test_rejected_multiline_leaves_no_partial_hold`: a multi-line allocation
     that failed on the second line left no hold on the first line and created no
     order.
   - `test_cancel_is_idempotent`, `test_expire_is_idempotent`,
     `test_ship_and_return_are_idempotent`: repeated cancel, expiry, ship, and
     return commands had single effects.
   - `test_capture_before_authorization_retained`: a capture with no prior
     authorization was accepted and moved the order to paid.
   - `test_late_capture_creates_one_compensating_refund`: a capture that arrived
     after cancellation recorded the outcome, requested exactly one compensating
     refund, did not reallocate the released stock, and a duplicate capture
     webhook was ignored.
   - `test_partial_shipment_bounds`, `test_return_bounds`: partial shipments and
     returns obeyed the ordered and shipped quantity bounds (over-ship and
     over-return were rejected).
   - `test_refund_budget_shared_and_no_double_count`: pending refunds reserved
     budget against the captured amount, and completing the same refund twice did
     not double count `refunded_amount`.
   - `test_outbox_claimers_disjoint`: three parallel `claim_outbox` callers using
     `FOR UPDATE SKIP LOCKED` received disjoint batches.

4. `verification.sql` was run twice and every one of its 8 accounting queries
   returned zero data rows:
   - Once against the state left by the test suite.
   - Once against a deliberately built mixed state (orders in expired, cancelled,
     fulfilling, and open-hold states, plus a partial return with a completed
     refund). Final inventory `SKU-1 (on_hand=98, reserved=5, available=93)` was
     consistent with the reserved-counter integrity check.

## Notes from execution

- The initial design used a nested savepoint in `create_order` to undo a partial
  multi-line allocation. Under the 50-buyer concurrency test this produced
  "cannot rollback to savepoint after a transaction restart" noise, because
  CockroachDB does not support `ROLLBACK TO SAVEPOINT` after a 40001 restart. The
  handler was changed to roll back the whole transaction on an out-of-stock line
  (no savepoint), which is the correct CockroachDB pattern. A rejected allocation
  therefore leaves no hold, no order, and no cached rejection; a later retry with
  the same key re-attempts.
- CockroachDB defaults to SERIALIZABLE; the connection also sets
  `default_transaction_isolation = 'serializable'` explicitly.

## What was NOT verified

- No multi-region or survival-goal testing (single-node only). Routing, surviving
  capacity, and recovery in a target topology are untested here.
- No changefeed or CDC delivery testing. The outbox is written and claimed, but
  no external relay or sink was exercised, and at-least-once or ordering behavior
  of a real sink was not tested.
- No real payment provider sandbox. The payment and refund flows are modeled with
  an in-database inbox (`payment_events`); provider identity, signature, and
  amount verification at the adapter boundary are described in the guide but not
  implemented or tested here.
- No sustained load or throughput testing (for example, counter-sharding under
  flash-sale contention). The concurrency test proves correctness at 50 buyers,
  not performance at scale.
- No access-control or authorization tests (append-only audit access, restricted
  payment reads). These are called out in the guide as requirements.
- TLS and certificate verification were not exercised (the local cluster ran
  insecure for the test run).

## How to reproduce

```bash
cockroach start-single-node --insecure --store=type=mem,size=1GiB \
  --listen-addr=localhost:26300 --http-addr=localhost:8095 --background
cockroach sql --insecure --host=localhost:26300 -e "CREATE DATABASE IF NOT EXISTS ordermgmt;"
cockroach sql --insecure --host=localhost:26300 --database=ordermgmt -f schema.sql
cockroach sql --insecure --host=localhost:26300 --database=ordermgmt -f seed.sql

python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
export DATABASE_URL="postgresql://root@localhost:26300/ordermgmt?sslmode=disable"

.venv/bin/python -m pytest test_reference.py -v
cockroach sql --insecure --host=localhost:26300 --database=ordermgmt -f verification.sql
```
