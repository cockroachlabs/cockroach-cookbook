# References and further reading

Every external source cited in this guide, grouped for quick access, plus related standards and tools. Follow the per-pattern links in each section for the specific behavior they document.

## CockroachDB documentation

**Transactions and concurrency**
- [Transactions](https://www.cockroachlabs.com/docs/stable/transactions)
- [Read Committed isolation](https://www.cockroachlabs.com/docs/stable/read-committed)
- [Transaction retry error reference (40001)](https://www.cockroachlabs.com/docs/stable/transaction-retry-error-reference)
- [SELECT ... FOR UPDATE](https://www.cockroachlabs.com/docs/stable/select-for-update)

**Schema and performance**
- [SQL performance best practices](https://www.cockroachlabs.com/docs/stable/performance-best-practices-overview)
- [Hash-sharded indexes](https://www.cockroachlabs.com/docs/stable/hash-sharded-indexes)
- [DECIMAL data type](https://www.cockroachlabs.com/docs/stable/decimal)
- [SQL feature support](https://www.cockroachlabs.com/docs/stable/sql-feature-support)
- [Row-Level TTL](https://www.cockroachlabs.com/docs/stable/row-level-ttl)
- [Triggers](https://www.cockroachlabs.com/docs/stable/triggers)

**Multi-region and resilience**
- [Multi-region overview](https://www.cockroachlabs.com/docs/stable/multiregion-overview)
- [Table localities](https://www.cockroachlabs.com/docs/stable/table-localities)
- [Multi-region survival goals](https://www.cockroachlabs.com/docs/stable/multiregion-survival-goals)
- [Follower reads](https://www.cockroachlabs.com/docs/stable/follower-reads)

**Change data capture**
- [Change data capture overview](https://www.cockroachlabs.com/docs/stable/change-data-capture-overview)
- [Changefeed messages](https://www.cockroachlabs.com/docs/stable/changefeed-messages)

**Security and licensing**
- [Authorization](https://www.cockroachlabs.com/docs/stable/authorization)
- [Security reference: authorization](https://www.cockroachlabs.com/docs/stable/security-reference/authorization)
- [Licensing FAQs](https://www.cockroachlabs.com/docs/stable/licensing-faqs)

## Standards

- [ISO 4217](https://www.iso.org/iso-4217-currency-codes.html): currency codes, used for the `currency` column throughout the guide.
- [ISO 20022](https://www.iso20022.org/): open standard for financial messaging (payments, securities, cards, trade). Relevant where an order system exchanges payment and remittance data with banks and payment networks. See [Representing money](./representing-money.md).

## Related tools

- [FabMQ](https://github.com/fabiog1901/fabmq): a queue built on CockroachDB that implements sharded, parallel claim semantics, an alternative to a hand-rolled poller for a high-volume outbox. See [External integration](./external-integration.md).

## Companion materials in this repository

- **Reference implementation** (`reference/`): the canonical schema, transaction handlers, regression tests, and accounting checks the guide is written against. Start with its `README.md`.
- **Order management agent** (`agent-demo/`): a small local app to connect a CockroachDB cluster and run the correctness scenarios live.
- **Agent skill** (`SKILL.md`): the instructions to hand to a coding agent to build and verify against a cluster.
