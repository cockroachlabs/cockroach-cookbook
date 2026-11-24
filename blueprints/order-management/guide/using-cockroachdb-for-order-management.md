# Using CockroachDB for order management

An order service appears to be a few tables but comprises five distinct workloads. Each has a different access pattern, failure mode, and tolerance for staleness. This page explains how to map each sub-workload to the appropriate CockroachDB feature, and how to combine the operations that must be correct together into a single transaction. A correct decomposition makes the rest of this guide straightforward. An incorrect one leads to overselling, double charges, or a cache used where a ledger is required.

## Decompose the workload, then pick the tool

Treat order management as five sub-workloads. Each requires a specific CockroachDB primitive. Using a single primitive for all of them over-engineers some parts and under-engineers others.

| Sub-workload | Access shape | Dominant risk | CockroachDB tool |
|---|---|---|---|
| **Order write path** | Short, bursty transactions; create/update one order and its lines | A retry creating a *second* order | `SERIALIZABLE` transaction + `idempotency_keys` row written in the same txn |
| **Inventory & reservations** | Many writers converging on a few hot SKU rows | Overselling; hot-row contention collapsing throughput | Guarded `UPDATE ... WHERE available >= qty` and `SELECT ... FOR UPDATE` under `SERIALIZABLE` |
| **Payment** | External, asynchronous, retried by design | Double charge; a captured payment never recorded | Outbox for intent out; `payment_events` inbox deduping provider callbacks by event id |
| **Fulfillment & status** | Moderate writes across many rows | Illegal state transitions; partial-shipment accounting | Guarded state-machine `UPDATE`s + append-only `order_events` |
| **History & ops reads** | Read-heavy, latency-tolerant | Over-provisioning the hot path to serve cold reads | Follower reads / bounded staleness |

**Order write path.** Creating an order is a short transaction: insert into `orders`, insert the `order_lines`, write the first `order_events` row, and record the `idempotency_keys` entry, all together. The one risk is duplication: mobile clients time out and resend, and the gateway retries. Insert the idempotency key *in the same transaction as the effect* so a duplicate collides on the primary key and returns the stored response instead of creating a second order. CockroachDB's default `SERIALIZABLE` isolation makes this an atomic all-or-nothing operation, and a `40001` retry under contention is re-run by the client retry loop ([transactions](https://www.cockroachlabs.com/docs/stable/transactions), [retry error reference](https://www.cockroachlabs.com/docs/stable/transaction-retry-error-reference)).

**Inventory & reservations.** This is the only sub-workload where many writers contend for the same rows. The oversell invariant (`committed + reserved ≤ on_hand`) must hold under full concurrency. Enforce it with a guarded decrement (`UPDATE inventory SET available = available - $qty WHERE sku = $sku AND available >= $qty`): zero rows affected is the rejection. Under `SERIALIZABLE` this is safe against write skew and lost updates. Use `SELECT ... FOR UPDATE` to serialize contending writers, which raises throughput and reduces tail latency on a hot row instead of letting writers collide and retry ([SELECT FOR UPDATE](https://www.cockroachlabs.com/docs/stable/select-for-update)). This is the most contention-sensitive part of the system; see [Transactions & SQL](./transactions-and-sql.md) and the dedicated inventory deep-dive.

**Payment.** Money movement resides in an external provider that is authoritative and asynchronous. Never call it from inside a transaction. Record your *intent* in an outbox row, commit, and let a relay make the call. Provider webhooks arrive at-least-once and out of order, so dedupe them in a `payment_events` inbox keyed by `provider_event_id` and advance order state monotonically. The provider is authoritative for the money; CockroachDB is authoritative for your recorded intent and outcome.

**Fulfillment & status.** An order follows a state machine: `created → paid → fulfilling → shipped → delivered`, with `cancelled`/`returned` branches. Every transition is a guarded `UPDATE ... WHERE id = $id AND status = $expected`: a stale or illegal transition touches zero rows and is rejected, not silently applied. Pair every transition with an append-only `order_events` insert in the same transaction so state and audit can never diverge.

**History & ops reads.** Order history, customer "my orders" views, and operational dashboards are read-heavy and do not require the most current data. Serve them from the nearest replica with follower reads / bounded staleness, which keeps cold reads off your leaseholders and out of the write hot path ([follower reads](https://www.cockroachlabs.com/docs/stable/follower-reads)).

## Core design rule: one serializable transaction, then an outbox

> [!TIP]
> **The primary design rule**
> Do all the money- and stock-critical mutations in **one `SERIALIZABLE` transaction**, and push everything external to an **outbox** relayed by a changefeed.

When an order is placed, four things must become true together or not at all:

1. **Decrement stock** (the guarded `UPDATE` on `inventory`, plus the `reservations` row).
2. **Create the order** (`orders` + `order_lines`, and the `idempotency_keys` entry).
3. **Write the audit event** (the first `order_events` row).
4. **Enqueue the outbox message** that will later drive payment, the warehouse, and shipping.

```sql
BEGIN;  -- SERIALIZABLE; wrap in a 40001 retry loop
  UPDATE inventory SET available = available - $qty
   WHERE sku = $sku AND available >= $qty;      -- 0 rows => out of stock, ROLLBACK
  INSERT INTO reservations (sku, order_id, qty, expires_at) VALUES (...);
  INSERT INTO orders (...) ; INSERT INTO order_lines (...);
  INSERT INTO idempotency_keys (key, response) VALUES ($key, $resp);  -- dup => return stored
  INSERT INTO order_events (order_id, seq, to_state, actor) VALUES ($id, 1, 'created', $who);
  INSERT INTO outbox (id, topic, payload) VALUES (...);   -- payment/fulfillment intent
COMMIT;
```

**Atomicity across these rows is the primary reason to use a distributed SQL database here.** A key-value or eventually-consistent store can scale the writes but cannot make "stock decremented," "order exists," and "audit recorded" a single indivisible fact. Two buyers can then read the same stock and both succeed, or an order can exist that never decremented inventory. CockroachDB provides distributed ACID transactions across the entire keyspace, so the invariant is enforced at the database rather than reconstructed by periodic reconciliation.

Everything external goes through the **outbox**, never a synchronous call inside the transaction. A [changefeed](https://www.cockroachlabs.com/docs/stable/change-data-capture-overview) streams outbox rows to Kafka, a webhook, cloud storage, or Pub/Sub with at-least-once, per-key-ordered delivery, so the payment call, the warehouse pick, and the shipping label are driven reliably *after* commit. Because delivery is at-least-once and only per-key ordered, every consumer dedupes by key and ignores messages it has already applied.

## Which reads must be fresh, and which may be stale

This split is a deliberate design decision.

- **Must be fresh: the oversell decision.** The read that feeds the inventory decrement sees the leaseholder: it is the current transaction's own guarded `UPDATE`, under `SERIALIZABLE`, optionally with `FOR UPDATE`. Never serve the stock-critical path from a stale replica.
- **May be stale: history, dashboards, "my orders."** These tolerate a bounded lag of a few seconds. Use follower reads so they scale on the nearest replica and never compete with the write path ([follower reads](https://www.cockroachlabs.com/docs/stable/follower-reads)). Follower reads are read-only by construction, which is exactly right: nothing that mutates money or stock should ever run against one.

## Where contention concentrates

On an ordinary day, load spreads across many SKUs and the system operates comfortably. During a product drop or flash sale, demand concentrates on a single SKU's inventory row, and that row's throughput then limits the throughput of the entire system. This is the predictable failure point. The tools are guarded writes, `SELECT ... FOR UPDATE` to serialize contenders, small single-batch transactions, and counter sharding for extreme cases, covered in full on the inventory page. Plan for the hot SKU before the sale, not during the incident.

## Topology at a glance

> [!NOTE]
> **Start simple, add regions when a requirement demands it**
> Begin single-region: one region, replicas across its availability zones. This survives node and zone failure with no failover downtime and keeps write latency low, and it is the correct starting point for almost every order service.

Adopt [multi-region](https://www.cockroachlabs.com/docs/stable/multiregion-overview) when you need **locality** (orders written close to customers on different continents) or **region survival** (the service keeps taking orders through the loss of a whole region). Then: home order rows to their region with `REGIONAL BY ROW`, make read-mostly reference data (catalog, SKU metadata) `GLOBAL` for fast local reads everywhere, and choose a survival goal: `ZONE` (survive a zone) or `REGION` (survive a region, at higher write latency). The companion multi-region page works these choices end to end; do not incur their latency cost until a locality or survival requirement demands it.
