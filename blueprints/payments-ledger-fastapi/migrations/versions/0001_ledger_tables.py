"""Ledger tables, constraints and the app's role.

Revision ID: 0001
Revises:
Create Date: 2026-10-30

CockroachDB runs each DDL statement as its own schema change, so Alembic doesn't wrap this
migration in one transaction. Every statement here is safe to run again.
"""
import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "accounts",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("kind", sa.String(length=10), server_default=sa.text("'customer'"), nullable=False),
        sa.Column("balance", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("kind IN ('customer', 'external')", name="accounts_kind_valid"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="accounts_currency_code"),
        sa.CheckConstraint("length(name) BETWEEN 1 AND 100", name="accounts_name_length"),
        # The rule the whole ledger depends on: a customer balance never goes below zero.
        sa.CheckConstraint("balance >= 0 OR kind = 'external'", name="accounts_no_overdraft"),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_table(
        "transfers",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("from_account_id", sa.Uuid(), nullable=False),
        sa.Column("to_account_id", sa.Uuid(), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("amount > 0", name="transfers_amount_positive"),
        sa.CheckConstraint("from_account_id <> to_account_id", name="transfers_distinct_accounts"),
        sa.CheckConstraint("length(idempotency_key) >= 1", name="transfers_key_not_empty"),
        sa.ForeignKeyConstraint(["from_account_id"], ["accounts.id"]),
        sa.ForeignKeyConstraint(["to_account_id"], ["accounts.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key", name="transfers_idempotency_key_key"),
        if_not_exists=True,
    )
    op.create_table(
        "entries",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("transfer_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("balance_after", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("amount <> 0", name="entries_amount_nonzero"),
        sa.ForeignKeyConstraint(["account_id"], ["accounts.id"]),
        sa.ForeignKeyConstraint(["transfer_id"], ["transfers.id"]),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_index(
        "entries_account_created_idx", "entries",
        ["account_id", sa.literal_column("created_at DESC")], if_not_exists=True,
    )
    op.create_index("entries_transfer_idx", "entries", ["transfer_id"], if_not_exists=True)

    # The app connects as ledger_app. It can move money but can't rewrite history:
    # transfers and entries are insert-only for it, and it can't change the schema.
    op.execute("CREATE ROLE IF NOT EXISTS ledger_app WITH LOGIN")
    op.execute("GRANT SELECT, INSERT, UPDATE ON TABLE accounts TO ledger_app")
    op.execute("GRANT SELECT, INSERT ON TABLE transfers, entries TO ledger_app")


def downgrade() -> None:
    raise RuntimeError("The ledger's history is not reversible; write a new migration instead.")
