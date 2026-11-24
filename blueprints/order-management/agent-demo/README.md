# Order Management Agent

A tiny, self-hosted demo: connect your own CockroachDB cluster, apply the Order Management schema, and run the correctness scenarios live. Then hand the included **agent skill** to your own coding agent (Claude Code, Cursor, Copilot) and have it build the rest against your cluster.

## Quick start

```bash
cd agent-demo
npm install
npm start           # serves http://localhost:4300
```

Open **http://localhost:4300**, then:

1. **Connect** — paste your CockroachDB connection string and test it.
2. **Apply schema** — creates the order/inventory/payment tables and seeds a hot SKU.
3. **Run the scenarios** — each runs live against your cluster with a pass/fail result:
   - Compete for the last unit (no overselling)
   - Retry a timed-out order (idempotency)
   - Duplicate payment callback (no double capture)
   - Recover from a partial failure (compensating action)
4. **Copy the skill** — give it to your agent to implement and verify the full service.

## Where it connects

- Use a CockroachDB Cloud connection string with `sslmode=verify-full`, or a local cluster (`postgresql://root@localhost:26257/ordermgmt_demo?sslmode=disable`).
- Point it at a database created for the demo: **Apply schema** creates the tables, and the scenarios reset the demo SKUs' stock and write test orders.

## Security

- The server listens on `127.0.0.1` only. Your connection string is sent only to it, used per request, and is **never written to disk or logged**.
- TLS follows the connection string: with `sslmode=verify-full` the server checks the cluster's certificate and host name. If your cluster uses its own CA, add `sslrootcert=<path to the CA file>`.

## What it demonstrates

The scenarios exercise the invariants from the guide: `SERIALIZABLE` transactions with a `40001` retry loop, guarded inventory decrements, idempotency keys, an inbox for duplicate callbacks, and compensating actions. The SQL is the same as the guide and was verified on CockroachDB v26.2.8.
