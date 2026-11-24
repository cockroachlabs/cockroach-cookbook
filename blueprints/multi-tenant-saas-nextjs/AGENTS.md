# Working in this repo (for coding agents)

This is a multi-tenant backend on CockroachDB with row-level security (RLS). Follow these rules
when you change it; `npm test` checks most of them.

## Tenant isolation

- Run every query on a tenant-owned table (`memberships`, `projects`, `tasks`) through
  `withTenant(tenantId, tx => ...)` in `lib/db.ts`. Outside it, those tables return no rows.
- Get `tenantId` from `authenticate()` in `lib/auth.ts`, never from the request body, a query
  string or a header the client controls.
- A new tenant-owned table needs, in the same change:
  - `tenant_id UUID NOT NULL` as the first primary key column: `PRIMARY KEY (tenant_id, id)`
  - `tenant_id` in every foreign key to another tenant-owned table, and in every unique constraint
  - `ENABLE ROW LEVEL SECURITY, FORCE ROW LEVEL SECURITY` and a `tenant_isolation` policy in `db/security.sql`
  - a grant to `saas_app`, and a test in `tests/tenancy.test.ts` that another tenant can't read or write it
- Never grant `saas_app` ownership, `BYPASSRLS` or admin.

## Schema changes

- Tables, columns, indexes, foreign keys and CHECK constraints: a Prisma migration in `prisma/migrations`.
  Start each new migration with `SET create_table_with_schema_locked = false;` if it creates tables.
- Roles, grants, functions and RLS policies: `db/security.sql`, written idempotently
  (`IF NOT EXISTS`, `OR REPLACE`). `prisma migrate deploy` can't apply RLS statements on CockroachDB.
- Keep `prisma/schema.prisma` in step with the migrations: `npm run db:check` must say "No difference detected".
- Never run `prisma migrate reset` or `DROP` against a database you didn't create for this task.

## Transactions

- Transactions are `SERIALIZABLE`. Code inside `transaction()` / `withTenant()` may run more than once on a
  40001 retry, so keep it free of side effects outside the database (no emails, HTTP calls or queue writes inside).
- Use UUID keys (`gen_random_uuid()`), not sequences or timestamps, as leading key columns.

## Before you finish

```sh
npm run typecheck && npm run db:check && npm test
```
