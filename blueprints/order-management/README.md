# Order management on CockroachDB

A blueprint for an order service that stays correct on money, stock and customer trust while many requests
compete for the same rows, payment providers retry their callbacks, and traffic jumps during a sale. Placing
an order is one `SERIALIZABLE` transaction: it claims the caller's idempotency key, reserves stock with a guarded
update, records the order and its audit event, and writes the outbox message that tells downstream systems.

| Directory | What it is |
|---|---|
| [`guide/`](guide) | The design, page by page: data model, transactions and retries, idempotency, reservations, money, payment callbacks, fulfillment and returns, the outbox, multi-region, security, and how to verify it |
| [`reference/`](reference) | The reference implementation in Python (psycopg 3): the schema, the transaction handlers, 12 regression tests and the accounting checks |
| [`agent-demo/`](agent-demo) | A small local web app (Node.js) that connects to your cluster and runs four correctness scenarios live |
| [`SKILL.md`](SKILL.md) | The agent skill: give it to your coding agent to build or extend the service against your cluster |

## Run it locally

You need the [`cockroach` binary](https://www.cockroachlabs.com/docs/stable/install-cockroachdb) (v26.2.7 or later)
and Python 3.10 or later. [`reference/README.md`](reference/README.md) has the steps: start a node, create the
`ordermgmt` database, apply `schema.sql` and `seed.sql`, then run the tests and the accounting checks. The tests
truncate the order tables, so run them only against a database created for them.

The tests are the acceptance criteria: 50 buyers competing for the last unit get exactly one order, a retried
request with the same idempotency key creates nothing new, an order that can't reserve every line holds nothing,
a capture that arrives before its authorization still counts, and a capture that arrives after cancellation
requests exactly one refund and ignores its duplicate.

To watch the same scenarios against your own cluster, run the demo (Node.js 20 or later):

```sh
cd agent-demo
npm install
npm start        # http://localhost:4300
```

## Run it on CockroachDB Basic

1. [Create a Basic cluster](https://www.cockroachlabs.com/docs/cockroachcloud/create-a-basic-cluster) and a SQL user,
   then run `CREATE DATABASE ordermgmt;` in a SQL shell on it.
2. Apply `reference/schema.sql` and `reference/seed.sql` to it, and set `DATABASE_URL` to that user's
   [connection string](https://www.cockroachlabs.com/docs/cockroachcloud/connect-to-your-cluster), with `/ordermgmt`
   as the database and `sslmode=verify-full`.
3. Run the tests and the accounting checks as in `reference/README.md`, or paste the same connection string into the demo.

On Basic you pay for the Request Units and storage the service uses, and the cluster's **Overview** page shows both.
They grow with the number of orders and with how many times each order is touched: reservation, capture, shipment
and return each write a few rows.

## How it grows

The same schema and transactions keep working as the service grows. Hot SKUs during a sale, regional placement of
orders and customers, survival goals, and the outbox's throughput limits are in
[`guide/multi-region-and-scale.md`](guide/multi-region-and-scale.md) and
[`guide/external-integration.md`](guide/external-integration.md).

## Scope

The reference is one merchant per database, USD with an explicit currency column, one full-capture payment attempt
per order, all-or-nothing initial reservations, split shipments, inspected returns, and unpaid whole-order
cancellation. Backorders, partial capture, multiple payment attempts, replacement orders and multiple stock locations
are extensions it doesn't implement. [`reference/VALIDATION.md`](reference/VALIDATION.md) records what was run and on
which release.
