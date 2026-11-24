"""The ledger's tables. Money is an integer count of the currency's minor unit (cents for USD)."""

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint, Uuid, func, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text("gen_random_uuid()"))
    name: Mapped[str] = mapped_column(String(100))
    currency: Mapped[str] = mapped_column(String(3))
    # 'customer' accounts can't go below zero; an 'external' account stands for money outside the
    # ledger (a bank, a card processor) and goes negative as money comes in.
    kind: Mapped[str] = mapped_column(String(10), server_default=text("'customer'"))
    balance: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint("kind IN ('customer', 'external')", name="accounts_kind_valid"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="accounts_currency_code"),
        CheckConstraint("length(name) BETWEEN 1 AND 100", name="accounts_name_length"),
        CheckConstraint("balance >= 0 OR kind = 'external'", name="accounts_no_overdraft"),
    )


class Transfer(Base):
    __tablename__ = "transfers"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text("gen_random_uuid()"))
    idempotency_key: Mapped[str] = mapped_column(String(255))
    from_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id"))
    to_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id"))
    amount: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint("amount > 0", name="transfers_amount_positive"),
        CheckConstraint("from_account_id <> to_account_id", name="transfers_distinct_accounts"),
        CheckConstraint("length(idempotency_key) >= 1", name="transfers_key_not_empty"),
        UniqueConstraint("idempotency_key", name="transfers_idempotency_key_key"),
    )


class Entry(Base):
    """One side of a transfer: a debit (negative) or a credit (positive) to one account."""

    __tablename__ = "entries"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text("gen_random_uuid()"))
    transfer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("transfers.id"))
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id"))
    amount: Mapped[int] = mapped_column(BigInteger)
    balance_after: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint("amount <> 0", name="entries_amount_nonzero"),
        Index("entries_transfer_idx", "transfer_id"),
    )


# An account's statement, newest first.
Index("entries_account_created_idx", Entry.account_id, Entry.created_at.desc())
