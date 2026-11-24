# Agent skill: Order management on CockroachDB

## Purpose

Build or extend an order-management service using the accompanying guide
(guide/ in this project). Use the guide's business invariants, SQL patterns, and stated tradeoffs.
Consult CockroachDB documentation for the selected release before using a feature.

## Establish the business contract

Identify the order and merchant scope, currencies, stock locations, payment attempt
and capture policy, reservation deadlines, cancellation rules, fulfillment rules,
refund policy, retention horizon, and regional recovery requirements.

The companion reference targets CockroachDB v26.2.8, one merchant per database,
USD, one full-capture payment attempt per order, all-or-nothing initial reservation,
split shipments, inspected returns, and unpaid whole-order cancellation. Treat
accepted backorders, paid partial cancellation, multi-attempt payments, partial
capture, replacement orders, and multiple stock locations as explicit extensions.
The stock-bucket DDL in the guide is an alternative design. The companion's
single-counter reservation handlers do not implement bucket allocation or transfer.

## Sources and schema

Read the companion files before implementing against their interfaces:

- reference/schema.sql: canonical tables and constraints.
- reference/reference.py: complete transaction handlers.
- reference/test_reference.py: executed regression scenarios.
- reference/verification.sql: cross-table accounting checks.
- reference/README.md: setup and scope.
- reference/VALIDATION.md: what was and was not verified.

If these files are not attached, obtain or reproduce the schema before claiming
that an example compiles. Keep schema, queries, and tests consistent. Use ordered
migrations for an existing deployment rather than recreating its tables.

## Invariants

- Stock: 0 <= reserved <= on_hand; reserved equals remaining held and allocated
  reservations. Available stock is computed as on_hand - reserved.
- Quantity: cumulative shipped + cancelled <= ordered; returned <= shipped.
- Money: use exact amounts with explicit currency and rounding policy; pending
  plus completed refunds cannot exceed the captured amount.
- Idempotency: a matching successful command replay returns the committed response
  without repeating its effects. Reject a changed request under the same key.
- Audit: a business event, its audit sequence, and its outbound intent commit
  together. Order sequences apply within one order, not globally across orders.

## Transaction patterns

1. Use SERIALIZABLE for the reference workflows. Retry the whole transaction on
   serialization failure with bounded backoff and jitter. Return after commit.
2. Scope command keys to the authorized operation owner. Store the request hash
   and response in the same transaction as the business effect. This is not a
   separately committed in-progress lease.
3. Insert parents before child rows. Acquire shared stock resources in a stable
   order. Validate positive quantities, trusted prices, and operation identifiers.
4. Reserve stock with a guarded UPDATE on reserved. Check the returned row count;
   zero rows rejects the allocation and rolls back dependent order writes.
5. Update reserved and on_hand, not the computed available column. A capture
   allocates held stock; shipment decreases both counters; expiry releases an
   unpaid hold once; a resellable return increases on_hand once.
6. Expiry and capture use the same order lock. Do not delete live reservations
   with TTL or assume a read-time filter changes the persisted reserved counter.
7. Guard lifecycle transitions. A status CHECK validates values, not the legal
   transition graph. Write the corresponding audit event in the same transaction.

## External effects and recovery

- Commit payment and refund intent before calling the provider. Reuse persisted
  provider operation keys. Keep network calls outside database retry loops.
- Verify provider identity, signature, account, reference, amount, and currency at
  the adapter boundary. Apply inbox receipts and local effects in one transaction.
- Accept verified capture outcomes even if authorization arrives later. A capture
  after cancellation or expiry records the financial outcome and requests one
  compensating refund; it does not revive an unavailable allocation.
- Persist or arrange recovery for valid early events whose dependencies are
  missing. Do not mark an unapplied event as permanently processed.
- Serialize refund requests and reserve budget for pending requests. Deduplicate
  completion by the persisted refund operation, not only the webhook ID.
- Persist an outbox claim lease before publishing; acknowledge only the current
  lease token. Destination idempotency remains required after reassignment.
- For CDC, account for at-least-once delivery and no ordering across distinct row
  keys. Use stable business event IDs and per-order sequences where appropriate.
- Recover ambiguous database commits with the same business key. Reconcile aged
  payment, refund, warehouse, and delivery obligations against authoritative state.

## Performance, deployment, and access

Use random UUIDs for distributed entity inserts and query-specific indexes for
history. A random key does not split a hot stock row. Measure contention before
adding stock buckets or changing isolation, and document their new correctness
requirements. Use follower reads only for explicitly stale-tolerant views.

Review the locality of every table on the transaction path. Row homing alone does
not restrict all replicas or guarantee local writes. Region survival adds WAN
coordination. Test routing, surviving capacity, and recovery in the target topology.

Use parameter binding, TLS certificate verification, dedicated service identities,
append-only application access to audit records, trusted server-side pricing, and
an explicit merchant authorization model. Keep credentials out of code and logs.

## Acceptance criteria

- Fifty concurrent buyers for one unit produce one successful order and 49 stock
  rejections, with counter/ledger agreement.
- Concurrent matching command keys produce one order and the same response;
  changed payloads conflict; rejected multi-line allocations leave no partial hold.
- Repeated expiry, cancellation, shipment, and return commands have single effects.
- Capture before authorization is retained; late capture after expiry/cancellation
  creates one compensating refund without reallocating released stock.
- Partial shipments and returns obey quantity bounds; pending refunds share the
  captured budget; duplicate refund completion does not increment it twice.
- Parallel outbox claimers are disjoint; expired claims can be recovered; stale
  claim tokens cannot acknowledge reassigned work.
- The accounting queries return no inconsistencies and access-control tests deny
  unauthorized audit updates and payment reads.

Run the companion suite where applicable, then add tests for the business-policy
extensions. Distinguish local SQL checks, integration tests, provider sandbox tests,
load tests, and regional failure drills in the handoff. Claim only checks executed
against the named implementation and environment.
