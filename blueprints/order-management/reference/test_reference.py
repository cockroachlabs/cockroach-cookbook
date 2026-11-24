"""Executed regression scenarios for the Order Management reference.

These implement the acceptance criteria from the companion guide. Each test
resets the database to the seed state first. Run with either:

    python -m pytest test_reference.py -v
    python test_reference.py

DATABASE_URL must point at a CockroachDB cluster with schema.sql applied.
"""

from __future__ import annotations

import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import psycopg

import reference as ref

CUSTOMER = "00000000-0000-0000-0000-000000000001"

_ALL_TABLES = [
    "return_lines", "returns", "shipment_lines", "shipments",
    "payment_events", "payment_transactions", "reservations",
    "order_events", "order_lines", "idempotency_keys", "outbox", "orders",
]


def _dsn():
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        raise RuntimeError("DATABASE_URL is not set")
    return dsn


def reset_state(conn):
    """Truncate all working tables and reset inventory to the seed state."""
    conn.execute("TRUNCATE " + ", ".join(_ALL_TABLES) + " CASCADE")
    conn.execute("UPDATE inventory SET on_hand = 1, reserved = 0 WHERE sku = 'SKU-HOT'")
    conn.execute("UPDATE inventory SET on_hand = 100, reserved = 0 WHERE sku = 'SKU-1'")


def _inv(conn, sku):
    return conn.execute(
        "SELECT on_hand, reserved, available FROM inventory WHERE sku = %s", (sku,)
    ).fetchone()


# --------------------------------------------------------------------------- #
# 1. Concurrency: 50 buyers, 1 unit -> exactly one success
# --------------------------------------------------------------------------- #
def test_concurrent_single_unit():
    admin = ref.connect(_dsn())
    reset_state(admin)

    def buyer(n):
        c = ref.connect(_dsn())
        try:
            return ref.create_order(
                c,
                idempotency_key=f"buy-{uuid.uuid4()}",
                customer_id=str(uuid.uuid4()),
                currency="USD",
                lines=[{"sku": "SKU-HOT", "qty": 1, "unit_price": "25.00"}],
            )
        finally:
            c.close()

    with ThreadPoolExecutor(max_workers=50) as pool:
        results = list(pool.map(buyer, range(50)))

    created = [r for r in results if r["status"] == "created"]
    rejected = [r for r in results if r["status"] == "out_of_stock"]
    assert len(created) == 1, f"expected 1 success, got {len(created)}"
    assert len(rejected) == 49, f"expected 49 rejections, got {len(rejected)}"

    on_hand, reserved, available = _inv(admin, "SKU-HOT")
    assert (on_hand, reserved, available) == (1, 1, 0), (on_hand, reserved, available)
    admin.close()
    print("test_concurrent_single_unit: PASS")


# --------------------------------------------------------------------------- #
# 2. Idempotency: matching keys collapse; changed payload conflicts; no partial hold
# --------------------------------------------------------------------------- #
def test_idempotent_create_and_conflict():
    admin = ref.connect(_dsn())
    reset_state(admin)

    key = f"order-{uuid.uuid4()}"
    lines = [{"sku": "SKU-1", "qty": 1, "unit_price": "10.00"}]

    def submit(_):
        c = ref.connect(_dsn())
        try:
            return ref.create_order(c, key, CUSTOMER, "USD", lines)
        finally:
            c.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        r1, r2 = list(pool.map(submit, range(2)))

    assert r1["status"] == "created" and r2["status"] == "created"
    assert r1["order_id"] == r2["order_id"], "same key must return the same order"

    order_count = admin.execute("SELECT count(*) FROM orders").fetchone()[0]
    assert order_count == 1, f"expected exactly 1 order, got {order_count}"
    assert _inv(admin, "SKU-1")[1] == 1, "exactly one hold"

    # Changed payload under the same key must conflict.
    conflict_raised = False
    c = ref.connect(_dsn())
    try:
        ref.create_order(c, key, CUSTOMER, "USD",
                         [{"sku": "SKU-1", "qty": 5, "unit_price": "10.00"}])
    except ref.IdempotencyConflict:
        conflict_raised = True
    finally:
        c.close()
    assert conflict_raised, "changed payload under same key must raise IdempotencyConflict"

    admin.close()
    print("test_idempotent_create_and_conflict: PASS")


def test_rejected_multiline_leaves_no_partial_hold():
    admin = ref.connect(_dsn())
    reset_state(admin)

    c = ref.connect(_dsn())
    try:
        res = ref.create_order(
            c, f"order-{uuid.uuid4()}", CUSTOMER, "USD",
            lines=[
                {"sku": "SKU-1", "qty": 1, "unit_price": "10.00"},
                {"sku": "SKU-HOT", "qty": 2, "unit_price": "25.00"},  # only 1 available
            ],
        )
    finally:
        c.close()

    assert res["status"] == "out_of_stock", res
    assert res["sku"] == "SKU-HOT", res
    assert _inv(admin, "SKU-1")[1] == 0, "no partial hold on SKU-1"
    assert _inv(admin, "SKU-HOT")[1] == 0, "no hold on SKU-HOT"
    assert admin.execute("SELECT count(*) FROM orders").fetchone()[0] == 0
    admin.close()
    print("test_rejected_multiline_leaves_no_partial_hold: PASS")


# --------------------------------------------------------------------------- #
# 3. Idempotent lifecycle commands: expiry / cancel / ship / return
# --------------------------------------------------------------------------- #
def _new_order(conn, sku="SKU-1", qty=2, price="10.00"):
    res = ref.create_order(conn, f"order-{uuid.uuid4()}", CUSTOMER, "USD",
                           [{"sku": sku, "qty": qty, "unit_price": price}])
    assert res["status"] == "created", res
    return uuid.UUID(res["order_id"])


def test_cancel_is_idempotent():
    admin = ref.connect(_dsn())
    reset_state(admin)
    c = ref.connect(_dsn())
    try:
        oid = _new_order(c)
        assert _inv(c, "SKU-1")[1] == 2
        r1 = ref.cancel_order(c, oid)
        r2 = ref.cancel_order(c, oid)
        assert r1["status"] == "cancelled"
        assert r2["status"] == "noop"
        assert _inv(c, "SKU-1")[1] == 0, "hold released exactly once"
    finally:
        c.close()
    admin.close()
    print("test_cancel_is_idempotent: PASS")


def test_expire_is_idempotent():
    admin = ref.connect(_dsn())
    reset_state(admin)
    c = ref.connect(_dsn())
    try:
        oid = _new_order(c)
        r1 = ref.expire_reservation(c, oid)
        r2 = ref.expire_reservation(c, oid)
        assert r1["status"] == "expired" and r1["released"] == 1
        assert r2["status"] == "noop"
        assert _inv(c, "SKU-1")[1] == 0, "hold released exactly once"
    finally:
        c.close()
    admin.close()
    print("test_expire_is_idempotent: PASS")


def test_ship_and_return_are_idempotent():
    admin = ref.connect(_dsn())
    reset_state(admin)
    c = ref.connect(_dsn())
    try:
        oid = _new_order(c, qty=2)
        ref.capture_payment(c, oid, "20.00", "USD", f"evt-{uuid.uuid4()}")

        ship_key = f"ship-{uuid.uuid4()}"
        s1 = ref.ship(c, oid, [{"line_no": 1, "qty": 2}], ship_key)
        s2 = ref.ship(c, oid, [{"line_no": 1, "qty": 2}], ship_key)
        assert s1["shipment_id"] == s2["shipment_id"], "replay returns same shipment"
        on_hand, reserved, _ = _inv(c, "SKU-1")
        assert (on_hand, reserved) == (98, 0), (on_hand, reserved)

        ret_key = f"ret-{uuid.uuid4()}"
        r1 = ref.return_items(c, oid, [{"line_no": 1, "qty": 1}], ret_key)
        r2 = ref.return_items(c, oid, [{"line_no": 1, "qty": 1}], ret_key)
        assert r1["return_id"] == r2["return_id"], "replay returns same return"
        assert _inv(c, "SKU-1")[0] == 99, "resellable restock applied once"
    finally:
        c.close()
    admin.close()
    print("test_ship_and_return_are_idempotent: PASS")


# --------------------------------------------------------------------------- #
# 4. Payment: capture before auth retained; late capture compensates once
# --------------------------------------------------------------------------- #
def test_capture_before_authorization_retained():
    admin = ref.connect(_dsn())
    reset_state(admin)
    c = ref.connect(_dsn())
    try:
        oid = _new_order(c, qty=2)
        # No prior authorize: a verified capture is still accepted.
        res = ref.capture_payment(c, oid, "20.00", "USD", f"evt-{uuid.uuid4()}")
        assert res["status"] == "captured", res
        assert c.execute("SELECT status FROM orders WHERE id = %s", (oid,)).fetchone()[0] == "paid"
        state = c.execute("SELECT state FROM payment_transactions WHERE order_id = %s",
                          (oid,)).fetchone()[0]
        assert state == "captured"
        # Held reservations are now committed; counter unchanged.
        assert _inv(c, "SKU-1")[1] == 2
    finally:
        c.close()
    admin.close()
    print("test_capture_before_authorization_retained: PASS")


def test_late_capture_creates_one_compensating_refund():
    admin = ref.connect(_dsn())
    reset_state(admin)
    c = ref.connect(_dsn())
    try:
        oid = _new_order(c, qty=2)
        ref.cancel_order(c, oid)                 # hold released, stock back
        assert _inv(c, "SKU-1")[1] == 0

        evt = f"evt-{uuid.uuid4()}"
        res = ref.capture_payment(c, oid, "20.00", "USD", evt)
        assert res["status"] == "captured_refund_requested", res
        assert res["refund_id"] is not None

        # Exactly one compensating refund requested, stock not reallocated.
        reqs = c.execute(
            "SELECT count(*) FROM outbox WHERE event_type = 'refund_requested' "
            "AND (payload->>'order_id') = %s", (str(oid),)).fetchone()[0]
        assert reqs == 1, f"expected 1 refund request, got {reqs}"
        assert _inv(c, "SKU-1")[1] == 0, "released stock must not be reallocated"
        assert c.execute("SELECT status FROM orders WHERE id = %s", (oid,)).fetchone()[0] == "cancelled"

        # Duplicate webhook for the same capture is ignored.
        dup = ref.capture_payment(c, oid, "20.00", "USD", evt)
        assert dup["status"] == "duplicate_ignored", dup
        reqs2 = c.execute(
            "SELECT count(*) FROM outbox WHERE event_type = 'refund_requested' "
            "AND (payload->>'order_id') = %s", (str(oid),)).fetchone()[0]
        assert reqs2 == 1, "duplicate capture must not add a second refund"
    finally:
        c.close()
    admin.close()
    print("test_late_capture_creates_one_compensating_refund: PASS")


# --------------------------------------------------------------------------- #
# 5. Bounds: partial ship/return; shared refund budget; no double refund
# --------------------------------------------------------------------------- #
def test_partial_shipment_bounds():
    admin = ref.connect(_dsn())
    reset_state(admin)
    c = ref.connect(_dsn())
    try:
        oid = _new_order(c, qty=3)
        ref.capture_payment(c, oid, "30.00", "USD", f"evt-{uuid.uuid4()}")

        ref.ship(c, oid, [{"line_no": 1, "qty": 2}], f"ship-{uuid.uuid4()}")

        # Shipping 2 more would exceed the ordered 3.
        over = False
        try:
            ref.ship(c, oid, [{"line_no": 1, "qty": 2}], f"ship-{uuid.uuid4()}")
        except ref.ShipmentError:
            over = True
        assert over, "over-shipment must be rejected"

        # The remaining 1 ships fine and completes the order.
        s = ref.ship(c, oid, [{"line_no": 1, "qty": 1}], f"ship-{uuid.uuid4()}")
        assert s["order_status"] == "shipped", s
        assert _inv(c, "SKU-1")[0] == 97
    finally:
        c.close()
    admin.close()
    print("test_partial_shipment_bounds: PASS")


def test_return_bounds():
    admin = ref.connect(_dsn())
    reset_state(admin)
    c = ref.connect(_dsn())
    try:
        oid = _new_order(c, qty=3)
        ref.capture_payment(c, oid, "30.00", "USD", f"evt-{uuid.uuid4()}")
        ref.ship(c, oid, [{"line_no": 1, "qty": 3}], f"ship-{uuid.uuid4()}")

        ref.return_items(c, oid, [{"line_no": 1, "qty": 2}], f"ret-{uuid.uuid4()}")
        over = False
        try:
            ref.return_items(c, oid, [{"line_no": 1, "qty": 2}], f"ret-{uuid.uuid4()}")
        except ref.ReturnError:
            over = True
        assert over, "returning more than shipped must be rejected"
    finally:
        c.close()
    admin.close()
    print("test_return_bounds: PASS")


def test_refund_budget_shared_and_no_double_count():
    admin = ref.connect(_dsn())
    reset_state(admin)
    c = ref.connect(_dsn())
    try:
        oid = _new_order(c, qty=3)
        ref.capture_payment(c, oid, "30.00", "USD", f"evt-{uuid.uuid4()}")
        ref.ship(c, oid, [{"line_no": 1, "qty": 3}], f"ship-{uuid.uuid4()}")

        pay_id = c.execute("SELECT id, amount FROM payment_transactions WHERE order_id = %s",
                           (oid,)).fetchone()

        # First return: refund 20 requested (pending).
        r1 = ref.return_items(c, oid, [{"line_no": 1, "qty": 2}], f"ret-{uuid.uuid4()}")
        refund_a = r1["refund_id"]
        assert refund_a is not None

        # A second refund request that would exceed the captured 30 is rejected
        # because 20 is already pending (budget is shared).
        budget_exceeded = False
        try:
            ref._request_refund(c, oid, pay_id[0], Decimal("20.00"), "manual")
        except ref.RefundBudgetError:
            budget_exceeded = True
        assert budget_exceeded, "pending refunds must reserve budget"

        # Complete refund A twice: refunded_amount increments once.
        ref.complete_refund(c, refund_a, "20.00")
        dup = ref.complete_refund(c, refund_a, "20.00")
        assert dup["status"] == "already_completed", dup
        refunded = c.execute(
            "SELECT refunded_amount FROM payment_transactions WHERE id = %s", (pay_id[0],)
        ).fetchone()[0]
        assert refunded == Decimal("20.00"), f"refunded_amount double counted: {refunded}"

        # With A completed, the remaining 10 budget allows a final return refund.
        r2 = ref.return_items(c, oid, [{"line_no": 1, "qty": 1}], f"ret-{uuid.uuid4()}")
        assert r2["refund_id"] is not None
        ref.complete_refund(c, r2["refund_id"], "10.00")
        refunded = c.execute(
            "SELECT refunded_amount, state FROM payment_transactions WHERE id = %s",
            (pay_id[0],)).fetchone()
        assert refunded[0] == Decimal("30.00") and refunded[1] == "refunded", refunded
    finally:
        c.close()
    admin.close()
    print("test_refund_budget_shared_and_no_double_count: PASS")


# --------------------------------------------------------------------------- #
# 6. Outbox relay: parallel claimers are disjoint
# --------------------------------------------------------------------------- #
def test_outbox_claimers_disjoint():
    admin = ref.connect(_dsn())
    reset_state(admin)
    # Generate some outbox rows.
    for _ in range(10):
        _new_order(admin, sku="SKU-1", qty=1)

    def claimer(name):
        c = ref.connect(_dsn())
        try:
            rows = ref.claim_outbox(c, worker=name, limit=4)
            return [str(r[0]) for r in rows]
        finally:
            c.close()

    with ThreadPoolExecutor(max_workers=3) as pool:
        batches = list(pool.map(claimer, ["w1", "w2", "w3"]))

    claimed = [i for b in batches for i in b]
    assert len(claimed) == len(set(claimed)), "claimers overlapped"
    admin.close()
    print("test_outbox_claimers_disjoint: PASS")


# --------------------------------------------------------------------------- #
# Runner for `python test_reference.py`
# --------------------------------------------------------------------------- #
def _all_tests():
    return [v for k, v in sorted(globals().items())
            if k.startswith("test_") and callable(v)]


if __name__ == "__main__":
    failures = 0
    for t in _all_tests():
        try:
            t()
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(f"{t.__name__}: FAIL -> {exc!r}")
    if failures:
        raise SystemExit(f"{failures} test(s) failed")
    print("ALL TESTS PASSED")
