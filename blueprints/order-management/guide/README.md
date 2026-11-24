# Order management on CockroachDB: the guide

Read it in this order. Each page states the rule, why it holds, and the SQL that enforces it.

1. [Why CockroachDB for Order Management](introduction.md)
2. [Terminology](terminology.md)
3. [Using CockroachDB for order management](using-cockroachdb-for-order-management.md)
4. [Architecture and request flow](architecture.md)

**Best practices**

5. [Data model (schema reference)](schema-design.md)
6. [Transactions, isolation and retries](transactions-and-sql.md)
7. [Order lifecycle and idempotency](order-lifecycle-and-idempotency.md)
8. [Inventory and reservations](inventory-and-reservations.md)
9. [Representing money](representing-money.md)
10. [Payments and callbacks](payments-and-callbacks.md)
11. [Fulfillment, partial shipments and returns](fulfillment-and-returns.md)
12. [External integration (outbox, CDC, sagas)](external-integration.md)
13. [Multi-region and scale](multi-region-and-scale.md)
14. [Security and access control](security-and-access-control.md)

**Build and verify**

15. [Setup](setup.md)
16. [Reference app](reference-app.md)
17. [Verification](verification.md)
18. [Troubleshooting and known limitations](troubleshooting.md)

**Then**

19. [Evaluation tasks (for AI agents)](evaluation-tasks.md)
20. [Conclusion and next steps](conclusion.md)
21. [References and further reading](references.md)
