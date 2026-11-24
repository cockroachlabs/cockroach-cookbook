# Conclusion and next steps

This guide has specified an order service with CockroachDB as its system of record: the data model, the transactional patterns that keep it correct, the integration seam to external systems, and the checks that prove it works. This page recaps the core path and its invariants, then lays out the concrete next steps to take a design from reading to production.

## Recap: the core path

Placing an order is a single `SERIALIZABLE` transaction that does four things together (claims the caller's idempotency key, performs a guarded inventory reservation, and writes the order, its line items, an audit event, and an outbox row) followed by asynchronous payment capture and fulfillment driven from the outbox. Because the four writes commit atomically, either the whole order is recorded or none of it is. See [Architecture and request flow](./architecture.md) for the end-to-end trace.

Every pattern in the guide exists to protect one of a small set of invariants:

- **No overselling.** For every SKU, `committed + reserved ≤ on_hand`, enforced by a guarded decrement and a `CHECK` backstop.
- **No double charge.** At most one successful capture per order attempt; refunds never exceed captures, enforced by a unique provider idempotency key, an inbox, and forward-only state transitions.
- **No lost or duplicated orders.** A retried request yields at most one order and the same response both times, enforced by the idempotency key recorded in the same transaction as its effect.
- **History cannot drift.** Every state change is recorded as an append-only event in the same transaction that makes the change, so state and history never disagree.
- **No lost or phantom external messages.** The transactional outbox guarantees a downstream message exists if and only if the business change committed, delivered at least once and never for a rolled-back change.

These invariants hold under concurrency, across systems you do not control, during peak load, which is exactly when they matter.

## Recommended next steps

### 1. Run the verification and evaluation suites

Before trusting a build, prove it against the guide's checks. The [Verification](./verification.md) suite contains executable checks for correctness, concurrency, idempotency, duplicate callbacks, and recovery, each with an explicit expected result. The [Evaluation tasks](./evaluation-tasks.md) pose the four highest-risk scenarios (winning the last unit, retrying a timed-out order, handling a duplicate payment callback, and recovering from a partial failure) as pass/fail tasks an agent can self-check. A build that passes all four has a correct core path.

### 2. Load-test the hot path at roughly 2x peak

Correctness at low load is not throughput at high load. Load-test the contended path (many concurrent buyers converging on one SKU) at approximately **2x expected peak**, and confirm both correctness (exactly one buyer wins the last unit; the rest receive `OUT_OF_STOCK`) and acceptable latency and retry rates under that pressure. If a single hot SKU flattens throughput, apply `SELECT ... FOR UPDATE` and, for genuine flash-sale items, counter sharding, as described in [Inventory and reservations](./inventory-and-reservations.md).

### 3. Decide single-region versus multi-region deliberately

Get single-region correctness first; multi-region is an extension that changes *where* data lives and *how far* a quorum travels, not the correctness primitives. Reach for it only for a real driver: latency near users, data residency, or surviving the loss of a whole region. Review the tradeoffs and table-locality choices in [Multi-region and scale](./multi-region-and-scale.md) before committing to a topology.

### 4. Confirm licensing for the features you depend on

Some capabilities this guide references (for example, certain changefeed sinks and multi-region SQL features) may be gated by licensing terms that vary by release. Confirm your entitlement on the target CockroachDB version **before** designing around any such feature, so a licensing constraint does not surface late.

> [!NOTE]
> **Verify against your target release**
> Feature availability, cluster setting names, and licensing terms can change between CockroachDB versions. Treat the specifics in this guide as patterns to confirm against the documentation for your release, and consult the official docs linked throughout before relying on any version-sensitive behavior.

## Where to go from here

With the suites passing, the hot path load-tested, the regional topology chosen, and licensing confirmed, the design is ready to harden for production: lock down access with least-privilege roles and TLS (see [Security and access control](./security-and-access-control.md)), and keep the symptom-to-resolution map in [Troubleshooting and known limitations](./troubleshooting.md) close during rollout. The result is an order service that stays correct on money, stock, and customer trust under the load that makes order management hard.
