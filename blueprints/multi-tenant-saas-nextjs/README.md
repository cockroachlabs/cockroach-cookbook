# multi-tenant-saas-nextjs

A multi-tenant SaaS backend on CockroachDB: Next.js route handlers, Prisma, and
row-level security (RLS) that keeps every tenant's rows away from every other tenant,
enforced by the database rather than by `WHERE` clauses you might forget.

- **Stack:** Next.js 16 (App Router route handlers), Prisma 6 with the `cockroachdb` provider, TypeScript, Vitest
- **Database:** CockroachDB v26.1 or later: a local single node, or a CockroachDB Basic cluster
- **Time:** about 15 minutes to run locally; the companion course takes about an hour
- **Cost:** nothing locally. A CockroachDB Basic cluster includes a free monthly allowance for pay-as-you-go
  organizations ([Plan a Basic cluster](https://docs.cockroachlabs.com/docs/cockroachcloud/plan-your-cluster-basic))

## What it builds

| Table | Scope | Notes |
|---|---|---|
| `tenants`, `users`, `api_keys` | global | looked up before the tenant is known (sign-up, authentication) |
| `memberships`, `projects`, `tasks` | per tenant | `tenant_id` leads every primary key; RLS on all three |

The API:

| Route | Does |
|---|---|
| `POST /api/signup` `{orgName, email}` | creates a tenant, its owner and an API key (shown once) |
| `GET/POST /api/projects` | lists or creates the caller's projects |
| `GET/POST /api/projects/:projectId/tasks` | lists or creates tasks in one of the caller's projects |
| `PATCH /api/tasks/:taskId` `{status}` | moves a task to `todo`, `doing` or `done` |

Every route but sign-up needs `Authorization: Bearer <api key>`.

## How tenant isolation works

1. Each request runs in one transaction that starts with
   `SELECT set_config('application_name', 'tenant:<uuid>', true)`. The `true` makes the
   setting last for that transaction only, so a pooled connection never carries it into the next request
   ([`lib/db.ts`](lib/db.ts)).
2. `current_tenant_id()` reads it back, returning `NULL` for anything that isn't a well-formed tenant setting
   ([`db/security.sql`](db/security.sql)).
3. A policy on each tenant-owned table, `USING (tenant_id = current_tenant_id()) WITH CHECK (...)`, hides
   other tenants' rows on reads and rejects writes for another tenant. No tenant set means no rows.
4. The app connects as `saas_app`, which owns no tables, and every table has `FORCE ROW LEVEL SECURITY`.

Two things RLS doesn't cover, and how this schema handles them
([Row-level security limitations](https://docs.cockroachlabs.com/docs/stable/row-level-security#limitations)):

- **Foreign key checks bypass RLS.** Each child table's foreign key includes `tenant_id`
  (`(tenant_id, project_id) REFERENCES projects (tenant_id, id)`), so a row can only point at a parent in its own tenant.
- **Unique constraints bypass RLS.** Each one includes `tenant_id` (`UNIQUE (tenant_id, name)`), so one tenant
  can't learn that another already used a name.

Because `tenant_id` leads the primary key, the policy turns into a scan of that tenant's key span, not a full table scan.

## Run it locally

Needs Node 20+ and the [`cockroach` binary](https://docs.cockroachlabs.com/docs/stable/install-cockroachdb).

```sh
npm install
npm run db:local        # starts an insecure single node on :26257 and creates the databases
cp .env.example .env    # the URLs db:local printed
npm run db:migrate      # Prisma migrations, then db/security.sql
npm test                # 12 integration tests against the local node
npm run dev             # http://localhost:3000
```

Try it:

```sh
KEY=$(curl -s -X POST localhost:3000/api/signup -H 'content-type: application/json' \
  -d '{"orgName":"Acme","email":"owner@example.com"}' | jq -r .apiKey)
curl -s -X POST localhost:3000/api/projects -H "authorization: Bearer $KEY" \
  -H 'content-type: application/json' -d '{"name":"Roadmap"}'
```

## Run it on CockroachDB Basic

1. [Create a Basic cluster](https://docs.cockroachlabs.com/docs/cockroachcloud/create-a-basic-cluster) and a SQL user,
   then copy its connection string from **Connect** ([Connect to your cluster](https://docs.cockroachlabs.com/docs/cockroachcloud/connect-to-your-cluster)).
2. Create the database: `CREATE DATABASE saas;`
3. Set `DIRECT_DATABASE_URL` to your SQL user's connection string for `saas`, and run `npm run db:migrate`.
4. Give the app role a password as that user: `ALTER ROLE saas_app WITH PASSWORD '<a strong password>';`
5. Set `DATABASE_URL` to the same host with `saas_app` and that password, then deploy the app.

This path follows the CockroachDB Cloud docs; the automated tests in this repo run against a local single node.

## Two things to know about Prisma on CockroachDB v26.1+

- **Tables are created schema-locked by default** (`create_table_with_schema_locked`), and `ADD CONSTRAINT`,
  which Prisma emits for every foreign key, can't unlock them automatically. The migration starts with
  `SET create_table_with_schema_locked = false;` ([online schema changes](https://docs.cockroachlabs.com/docs/stable/online-schema-changes#improve-changefeed-performance-with-schema_locked)).
- **`prisma migrate deploy` can't apply RLS statements** (`ALTER TABLE ... ROW LEVEL SECURITY`, `CREATE POLICY`):
  it fails with "only implemented in the declarative schema changer". [`scripts/apply-security.mjs`](scripts/apply-security.mjs)
  sends them one at a time, which works. `npm run db:migrate` runs both steps.

## Transactions and retries

CockroachDB runs transactions at `SERIALIZABLE` by default. When two transactions conflict, one is aborted with
SQLSTATE `40001` and must be retried ([transaction retry errors](https://docs.cockroachlabs.com/docs/stable/transaction-retry-error-reference)).
`transaction()` in [`lib/db.ts`](lib/db.ts) retries the whole transaction with exponential backoff and jitter; Prisma reports the abort as `P2034`.
The test suite runs 20 concurrent read-modify-write transactions on one row and checks that all 20 land.

## Start small, grow without switching

- The same code runs on a laptop node and on a CockroachDB Basic cluster that scales to zero when idle. If the app
  later needs more throughput, more regions or to survive a region failure, the database you started on
  already does that, behind the same PostgreSQL wire protocol, Prisma and driver.
- If your app uses a PostgreSQL extension, check [PostgreSQL compatibility](https://docs.cockroachlabs.com/docs/stable/postgresql-compatibility) before you start.

## Checks

| Command | What it proves |
|---|---|
| `npm test` | tenant isolation, cross-tenant writes refused, constraints, retries, the HTTP routes |
| `npm run typecheck` | the TypeScript compiles |
| `npm run db:check` | `schema.prisma` matches the migrations |
| `npm run build` | the production build succeeds |

Verified on CockroachDB v26.1.4 and Node 24, October 2026.

## License

Apache-2.0
