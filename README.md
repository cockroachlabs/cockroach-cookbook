# Cockroach Cookbook

Complete, runnable CockroachDB projects. Each one runs on its own, has its own README and `AGENTS.md`,
and its tests run in CI against the latest CockroachDB.

- **Blueprints** are complete workload designs: the data model, the transactions, and what happens when
  things fail, as a working application with tests.
- **Recipes** are single patterns you can run and test on their own.
- **Migrations** move an existing application to CockroachDB and show each change it needed.

## Blueprints

| Project | What it builds | Stack |
|---|---|---|
| [`multi-tenant-saas-nextjs`](blueprints/multi-tenant-saas-nextjs) | A multi-tenant SaaS backend where row-level security keeps each tenant's data apart, then the same app grown to three regions (tags `stage-1-basic` to `stage-3-multi-region`) | Next.js 16, Prisma 6, TypeScript |
| [`payments-ledger-fastapi`](blueprints/payments-ledger-fastapi) | A double-entry payments ledger that stays correct under concurrent transfers | FastAPI, SQLAlchemy 2, `sqlalchemy-cockroachdb`, Python |
| [`order-management`](blueprints/order-management) | An order service where stock, idempotency keys, payment callbacks and the outbox stay correct under concurrent orders and retries, with a design guide, a reference implementation and a demo you point at your own cluster | Python (psycopg 3), Node.js (Express, `pg`) |

## Recipes

| Project | What it shows | Stack |
|---|---|---|
| [`transaction-patterns`](recipes/transaction-patterns) | Write skew, `SERIALIZABLE`, `READ COMMITTED` and a retry loop for `40001`, the same in four languages | Python (psycopg 3), TypeScript (`pg`), Go (pgx), Java (JDBC) |

## Migrations

| Project | What it moves | Stack |
|---|---|---|
| [`miniflux-port`](migrations/miniflux-port) | Miniflux 2.3.5, an open-source feed reader, ported to CockroachDB as 13 patches, with a MOLT move of an existing database | Go, `lib/pq`, MOLT |

Several projects go with free courses in [Cockroach University](https://learn.cockroachlabs.com).

## Use one project

Clone the repo and work in the project's directory:

```sh
git clone https://github.com/cockroachlabs/cockroach-cookbook.git
cd cockroach-cookbook/blueprints/multi-tenant-saas-nextjs
```

To fetch one project without the others, use a sparse checkout:

```sh
git clone --filter=blob:none --sparse https://github.com/cockroachlabs/cockroach-cookbook.git
cd cockroach-cookbook && git sparse-checkout set blueprints/multi-tenant-saas-nextjs
```

Every project runs against a local single node (the `cockroach` binary, v26.1 or later) or a
CockroachDB Basic cluster. Its README says how.

## How the projects are kept

- **Tested.** `.github/workflows/ci.yml` runs each project's checks, migrations and tests against
  `cockroachdb/cockroach:latest`, on every change to that project and weekly.
- **Versioned per project.** Tags are prefixed with the project's path, for example
  `blueprints/multi-tenant-saas-nextjs/v1.0.0`. A course or guide pins the tag it was written from.
- **Standard tools only.** Standard drivers, ORMs and official helpers; no pre-1.0 libraries on a money path.
- **Honest about trade-offs.** Each README states what its choices cost, with measured numbers where it can.

## License

Apache-2.0
