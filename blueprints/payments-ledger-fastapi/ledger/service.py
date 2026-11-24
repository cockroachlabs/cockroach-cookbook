"""Ledger operations. Each public function runs as one transaction through db.transaction."""

import uuid
from dataclasses import dataclass

from sqlalchemy import case, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from .db import transaction
from .models import Account, Entry, Transfer


class NotFound(Exception):
    pass


class InsufficientFunds(Exception):
    pass


class CurrencyMismatch(Exception):
    pass


class IdempotencyKeyReused(Exception):
    """The key was already used for a transfer with different details."""


@dataclass(frozen=True)
class TransferResult:
    transfer: dict
    replayed: bool


def _account_dict(a: Account) -> dict:
    return {"id": str(a.id), "name": a.name, "currency": a.currency, "kind": a.kind,
            "balance": a.balance, "created_at": a.created_at.isoformat()}


def _transfer_dict(t: Transfer) -> dict:
    return {"id": str(t.id), "idempotency_key": t.idempotency_key, "from_account_id": str(t.from_account_id),
            "to_account_id": str(t.to_account_id), "amount": t.amount, "currency": t.currency,
            "created_at": t.created_at.isoformat()}


def _constraint(e: IntegrityError) -> str | None:
    diag = getattr(e.orig, "diag", None)
    return getattr(diag, "constraint_name", None)


def create_account(name: str, currency: str, kind: str = "customer") -> dict:
    def fn(s: Session) -> dict:
        account = s.scalars(
            insert(Account).values(name=name, currency=currency, kind=kind).returning(Account)
        ).one()
        return _account_dict(account)

    return transaction(fn)


def get_account(account_id: uuid.UUID) -> dict:
    def fn(s: Session) -> dict:
        account = s.get(Account, account_id)
        if account is None:
            raise NotFound("account not found")
        return _account_dict(account)

    return transaction(fn)


def list_entries(account_id: uuid.UUID, limit: int = 50) -> list[dict]:
    def fn(s: Session) -> list[dict]:
        if s.get(Account, account_id) is None:
            raise NotFound("account not found")
        rows = s.scalars(
            select(Entry).where(Entry.account_id == account_id)
            .order_by(Entry.created_at.desc(), Entry.id).limit(limit)
        )
        return [{"id": str(e.id), "transfer_id": str(e.transfer_id), "amount": e.amount,
                 "balance_after": e.balance_after, "created_at": e.created_at.isoformat()} for e in rows]

    return transaction(fn)


def transfer(idempotency_key: str, from_id: uuid.UUID, to_id: uuid.UUID, amount: int, currency: str) -> TransferResult:
    """Move amount from one account to another, at most once per idempotency key."""
    request = {"from_account_id": str(from_id), "to_account_id": str(to_id), "amount": amount, "currency": currency}

    def fn(s: Session) -> TransferResult:
        # 1. Lock both accounts, always in the same order, before anything reads them. Concurrent
        #    transfers between the same accounts then queue here instead of conflicting and retrying.
        locked = s.execute(
            select(Account.id, Account.currency)
            .where(Account.id.in_([from_id, to_id]))
            .order_by(Account.id)
            .with_for_update()
        ).all()
        if len(locked) != 2:
            raise NotFound("account not found")
        if any(row.currency != currency for row in locked):
            raise CurrencyMismatch(f"both accounts must hold {currency}")

        # 2. Claim the key. If another transfer already holds it, return that one instead.
        created = s.scalars(
            insert(Transfer)
            .values(idempotency_key=idempotency_key, from_account_id=from_id, to_account_id=to_id,
                    amount=amount, currency=currency)
            .on_conflict_do_nothing(index_elements=["idempotency_key"])
            .returning(Transfer)
        ).one_or_none()
        if created is None:
            existing = s.scalars(select(Transfer).where(Transfer.idempotency_key == idempotency_key)).one()
            result = _transfer_dict(existing)
            if {k: result[k] for k in request} != request:
                raise IdempotencyKeyReused("idempotency key was already used for a different transfer")
            return TransferResult(result, replayed=True)

        # 3. Move the money in one statement. The accounts_no_overdraft constraint rejects it if the
        #    source would go below zero, whatever the code above did or didn't check.
        moved = s.execute(
            update(Account)
            .where(Account.id.in_([from_id, to_id]))
            .values(balance=Account.balance + case((Account.id == to_id, amount), else_=-amount))
            .returning(Account.id, Account.balance)
        ).all()
        balances = {row.id: row.balance for row in moved}

        # 4. Record both sides. Debits and credits of a transfer always sum to zero.
        s.execute(insert(Entry).values([
            {"transfer_id": created.id, "account_id": from_id, "amount": -amount, "balance_after": balances[from_id]},
            {"transfer_id": created.id, "account_id": to_id, "amount": amount, "balance_after": balances[to_id]},
        ]))
        return TransferResult(_transfer_dict(created), replayed=False)

    for attempt in (1, 2):
        try:
            return transaction(fn)
        except IntegrityError as e:
            if _constraint(e) == "accounts_no_overdraft":
                raise InsufficientFunds("insufficient funds") from e
            raise
        except DBAPIError as e:
            # 40003: the commit may or may not have happened. Running the transfer again is safe,
            # because the idempotency key makes a second run return the first one.
            if attempt == 1 and getattr(e.orig, "sqlstate", None) == "40003":
                continue
            raise
