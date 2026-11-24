import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import create_engine, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError

from ledger import service
from ledger.config import env
from ledger.db import engine, transaction
from ledger.models import Account


def funded(amount: int, currency: str = "USD") -> tuple[dict, dict]:
    """A new customer account holding amount, funded from a new external account."""
    bank = service.create_account("Bank", currency, "external")
    alice = service.create_account("Alice", currency)
    service.transfer(f"fund-{uuid.uuid4()}", uuid.UUID(bank["id"]), uuid.UUID(alice["id"]), amount, currency)
    return bank, alice


def ids(*accounts: dict) -> list[uuid.UUID]:
    return [uuid.UUID(a["id"]) for a in accounts]


def test_transfer_moves_money_and_records_both_sides():
    bank, alice = funded(10_000)
    bob = service.create_account("Bob", "USD")
    result = service.transfer("t-" + str(uuid.uuid4()), *ids(alice, bob), 2_500, "USD")
    assert not result.replayed
    assert service.get_account(ids(alice)[0])["balance"] == 7_500
    assert service.get_account(ids(bob)[0])["balance"] == 2_500
    entries = service.list_entries(ids(bob)[0])
    assert [(e["amount"], e["balance_after"]) for e in entries] == [(2_500, 2_500)]


def test_overdraft_is_rejected_and_nothing_is_written():
    bank, alice = funded(1_000)
    bob = service.create_account("Bob", "USD")
    key = "t-" + str(uuid.uuid4())
    with pytest.raises(service.InsufficientFunds):
        service.transfer(key, *ids(alice, bob), 1_001, "USD")
    assert service.get_account(ids(alice)[0])["balance"] == 1_000
    with engine.connect() as c:
        assert c.scalar(text("SELECT count(*) FROM transfers WHERE idempotency_key = :k"), {"k": key}) == 0


def test_concurrent_transfers_never_overdraw():
    # 40 transfers of 300 race to spend 1,000: exactly 3 can succeed.
    bank, alice = funded(1_000)
    bob = service.create_account("Bob", "USD")
    src, dst = ids(alice, bob)

    def attempt(i: int) -> str:
        try:
            service.transfer(f"race-{uuid.uuid4()}", src, dst, 300, "USD")
            return "ok"
        except service.InsufficientFunds:
            return "insufficient"

    with ThreadPoolExecutor(max_workers=20) as pool:
        outcomes = list(pool.map(attempt, range(40)))

    assert outcomes.count("ok") == 3
    assert outcomes.count("insufficient") == 37
    assert service.get_account(src)["balance"] == 100
    assert service.get_account(dst)["balance"] == 900


def test_opposing_transfers_between_the_same_accounts_all_commit():
    # A->B and B->A at the same time contend on the same two rows in opposite order.
    _, a = funded(10_000)
    _, b = funded(10_000)
    pa, pb = ids(a, b)

    def move(i: int) -> None:
        src, dst = (pa, pb) if i % 2 else (pb, pa)
        service.transfer(f"swap-{uuid.uuid4()}", src, dst, 10, "USD")

    with ThreadPoolExecutor(max_workers=10) as pool:
        list(pool.map(move, range(60)))

    assert service.get_account(pa)["balance"] + service.get_account(pb)["balance"] == 20_000
    assert service.get_account(pa)["balance"] == 10_000


def test_same_idempotency_key_applies_once_even_concurrently():
    bank, alice = funded(5_000)
    bob = service.create_account("Bob", "USD")
    src, dst = ids(alice, bob)
    key = "pay-" + str(uuid.uuid4())

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(lambda _: service.transfer(key, src, dst, 1_000, "USD"), range(10)))

    assert len({r.transfer["id"] for r in results}) == 1
    assert sum(not r.replayed for r in results) == 1
    assert service.get_account(src)["balance"] == 4_000
    assert service.get_account(dst)["balance"] == 1_000


def test_reusing_a_key_for_a_different_transfer_is_rejected():
    bank, alice = funded(5_000)
    bob = service.create_account("Bob", "USD")
    key = "pay-" + str(uuid.uuid4())
    service.transfer(key, *ids(alice, bob), 100, "USD")
    with pytest.raises(service.IdempotencyKeyReused):
        service.transfer(key, *ids(alice, bob), 200, "USD")


def test_an_ambiguous_commit_is_resolved_by_the_idempotency_key(monkeypatch):
    # Simulate the case CockroachDB reports as 40003: the transfer committed, but the
    # error reached the app instead of the result.
    class ResultIsAmbiguous(Exception):
        sqlstate = "40003"

    real, calls = service.transaction, []

    def commit_then_fail(fn):
        result = real(fn)
        calls.append(result)
        if len(calls) == 1:
            raise DBAPIError("COMMIT", {}, ResultIsAmbiguous("result is ambiguous"))
        return result

    _, alice = funded(1_000)
    bob = service.create_account("Bob", "USD")
    monkeypatch.setattr(service, "transaction", commit_then_fail)
    result = service.transfer("t-" + str(uuid.uuid4()), *ids(alice, bob), 400, "USD")
    monkeypatch.undo()

    assert result.replayed  # the second run found the first one's key
    assert service.get_account(ids(alice)[0])["balance"] == 600  # moved once, not twice


def test_currency_mismatch_and_unknown_account():
    _, usd = funded(1_000, "USD")
    eur = service.create_account("Euro account", "EUR")
    with pytest.raises(service.CurrencyMismatch):
        service.transfer("t-" + str(uuid.uuid4()), *ids(usd, eur), 100, "USD")
    with pytest.raises(service.NotFound):
        service.transfer("t-" + str(uuid.uuid4()), ids(usd)[0], uuid.uuid4(), 100, "USD")


def test_a_conflicting_write_makes_the_transaction_retry():
    _, alice = funded(1_000)
    account_id = uuid.UUID(alice["id"])
    other_client = create_engine(env("MIGRATION_DATABASE_URL"), isolation_level="AUTOCOMMIT")
    attempts = []

    def rename(s):
        attempts.append(1)
        s.scalar(select(Account.name).where(Account.id == account_id))
        if len(attempts) == 1:
            # Another client changes the row after this transaction read it and before it writes.
            with other_client.connect() as c:
                c.execute(text("UPDATE accounts SET name = 'Alice B' WHERE id = :id"), {"id": account_id})
        s.execute(update(Account).where(Account.id == account_id).values(name="Alice C"))

    transaction(rename)
    other_client.dispose()
    assert len(attempts) == 2  # CockroachDB returned 40001 once; run_transaction ran it again
    assert service.get_account(account_id)["name"] == "Alice C"


def test_the_books_balance():
    # Every transfer's entries sum to zero, and every balance equals the sum of its entries.
    with engine.connect() as c:
        assert c.scalar(text("SELECT count(*) FROM (SELECT transfer_id FROM entries GROUP BY transfer_id HAVING sum(amount) <> 0)")) == 0
        assert c.scalar(text("""
            SELECT count(*) FROM accounts a
            LEFT JOIN (SELECT account_id, sum(amount) AS total FROM entries GROUP BY account_id) e ON e.account_id = a.id
            WHERE a.balance <> coalesce(e.total, 0)""")) == 0


def test_the_constraint_holds_even_for_sql_that_skips_the_app():
    _, alice = funded(500)
    owner = create_engine(env("MIGRATION_DATABASE_URL"))
    with owner.connect() as c, pytest.raises(IntegrityError) as raised:
        c.execute(text("UPDATE accounts SET balance = balance - 501 WHERE id = :id"), {"id": alice["id"]})
    owner.dispose()
    # The message shows the constraint's expression; its name is in the error's diagnostics.
    assert raised.value.orig.sqlstate == "23514"
    assert raised.value.orig.diag.constraint_name == "accounts_no_overdraft"


def test_app_role_cannot_rewrite_history():
    with engine.connect() as c, pytest.raises(ProgrammingError, match="privilege"):
        c.execute(text("UPDATE entries SET amount = amount * 2"))
