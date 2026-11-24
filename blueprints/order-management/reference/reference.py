"""Order Management reference handlers for CockroachDB.

Design notes
------------
Single-counter reservation. inventory carries on_hand and reserved; available is
the computed column on_hand - reserved. There are no stock buckets.

Counter rules (consistent with the companion guide):
  - create_order:       reserved += qty, reservation 'held'          (guarded)
  - capture_payment:    'held' -> 'committed', no counter change      (allocates held stock)
  - expire_reservation: reserved -= qty, 'held' -> 'expired'          (unpaid hold, once)
  - cancel_order:       reserved -= qty, 'held' -> 'released'         (unpaid, whole order)
  - ship:               on_hand -= qty, reserved -= qty              (both counters)
  - return_items:       on_hand += qty (resellable), once per command

Every handler runs in a SERIALIZABLE transaction with a bounded retry loop on
SQLSTATE 40001 (and on the idempotency-claim race, which surfaces as a unique
violation). Handlers return after the transaction commits.

The accounting invariant the handlers preserve, checked by verification.sql, is:

  inventory.reserved == SUM(qty of active held/committed reservations for the sku)
                        - SUM(qty already shipped for that sku)

Shipping decrements the reserved counter while the committed reservation row
stays in place, so the shipped total is subtracted to recover the remaining hold.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import random
import time
import uuid
from decimal import Decimal

import psycopg
from psycopg.types.json import Json

MAX_RETRIES = 50
_BACKOFF_BASE = 0.005  # seconds
_BACKOFF_CAP = 0.5     # seconds


# --------------------------------------------------------------------------- #
# Errors
# --------------------------------------------------------------------------- #
class OrderError(Exception):
    """Base class for business-rule errors raised by the handlers."""


class IdempotencyConflict(OrderError):
    """Same command key replayed with a different request payload."""


class ShipmentError(OrderError):
    """A shipment violates quantity bounds or available stock."""


class ReturnError(OrderError):
    """A return exceeds the shipped quantity."""


class RefundBudgetError(OrderError):
    """A refund request would exceed the captured amount budget."""


class RetryExhausted(OrderError):
    """The serializable retry loop gave up."""


class _OutOfStock(Exception):
    """Internal signal used to roll back a partial multi-line allocation."""

    def __init__(self, sku: str):
        super().__init__(sku)
        self.sku = sku


# --------------------------------------------------------------------------- #
# Connection and transaction wrapper
# --------------------------------------------------------------------------- #
def connect(dsn: str | None = None) -> psycopg.Connection:
    """Open a connection configured for serializable transactions.

    Reads DATABASE_URL from the environment when dsn is not given.
    """
    dsn = dsn or os.environ.get("DATABASE_URL")
    if not dsn:
        raise RuntimeError("DATABASE_URL is not set")
    conn = psycopg.connect(dsn, autocommit=True)
    # CockroachDB defaults to SERIALIZABLE; set it explicitly so intent is clear
    # and so the reference is correct even if a server default is changed.
    conn.execute("SET default_transaction_isolation = 'serializable'")
    return conn


def _sleep_backoff(attempt: int) -> None:
    delay = min(_BACKOFF_CAP, _BACKOFF_BASE * (2 ** attempt))
    time.sleep(random.uniform(0, delay))


def serializable_retry(fn):
    """Run fn inside one SERIALIZABLE transaction, retrying on 40001.

    A unique violation from the idempotency-key claim is a lost race against a
    concurrent identical command; it is retried so the replay returns the cached
    response. The transaction commits when fn returns normally.
    """

    @functools.wraps(fn)
    def wrapper(conn: psycopg.Connection, *args, **kwargs):
        last_exc = None
        for attempt in range(MAX_RETRIES):
            try:
                with conn.transaction():
                    return fn(conn, *args, **kwargs)
            except _OutOfStock as exc:
                # A line could not be reserved. Raising rolled back the whole
                # transaction, so there is no partial hold and no order. CRDB does
                # not support ROLLBACK TO SAVEPOINT after a restart, so the whole
                # allocation is rolled back rather than using a nested savepoint.
                return {"status": "out_of_stock", "sku": exc.sku}
            except (psycopg.errors.SerializationFailure,
                    psycopg.errors.UniqueViolation) as exc:
                last_exc = exc
                _sleep_backoff(attempt)
                continue
        raise RetryExhausted(
            f"{fn.__name__} exhausted {MAX_RETRIES} retries"
        ) from last_exc

    return wrapper


# --------------------------------------------------------------------------- #
# Small SQL helpers
# --------------------------------------------------------------------------- #
def _money(value) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"))


def _next_seq(conn, order_id) -> int:
    return conn.execute(
        "SELECT COALESCE(MAX(seq), 0) + 1 FROM order_events WHERE order_id = %s",
        (order_id,),
    ).fetchone()[0]


def _advance_order(conn, order_id, from_state, to_state, actor, payload):
    """Write the audit event and move the order status in one step."""
    seq = _next_seq(conn, order_id)
    conn.execute(
        """INSERT INTO order_events (order_id, seq, from_state, to_state, actor, payload)
           VALUES (%s, %s, %s, %s, %s, %s)""",
        (order_id, seq, from_state, to_state, actor, Json(payload)),
    )
    conn.execute(
        "UPDATE orders SET status = %s, version = version + 1, updated_at = now() WHERE id = %s",
        (to_state, order_id),
    )


def _audit(conn, order_id, actor, note, payload=None):
    """Record a business event that does not change the order status."""
    status = conn.execute(
        "SELECT status FROM orders WHERE id = %s", (order_id,)
    ).fetchone()[0]
    seq = _next_seq(conn, order_id)
    body = {"note": note}
    if payload:
        body.update(payload)
    conn.execute(
        """INSERT INTO order_events (order_id, seq, from_state, to_state, actor, payload)
           VALUES (%s, %s, %s, %s, %s, %s)""",
        (order_id, seq, status, status, actor, Json(body)),
    )


def _outbox(conn, aggregate, event_type, payload):
    conn.execute(
        "INSERT INTO outbox (aggregate, event_type, payload) VALUES (%s, %s, %s)",
        (aggregate, event_type, Json(payload)),
    )


def _fingerprint(*parts) -> str:
    return hashlib.sha256(
        json.dumps(parts, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def _normalize_lines(lines):
    out = []
    for i, line in enumerate(lines, start=1):
        out.append(
            {
                "line_no": i,
                "sku": line["sku"],
                "qty": int(line["qty"]),
                "unit_price": _money(line["unit_price"]),
                "discount": _money(line.get("discount", 0)),
                "tax": _money(line.get("tax", 0)),
            }
        )
    return out


def _captured_payment(conn, order_id):
    """Return (id, amount, refunded_amount, state) of the captured payment, locked."""
    return conn.execute(
        """SELECT id, amount, refunded_amount, state
           FROM payment_transactions
           WHERE order_id = %s AND state IN ('captured', 'refunded')
           FOR UPDATE
           LIMIT 1""",
        (order_id,),
    ).fetchone()


# --------------------------------------------------------------------------- #
# create_order
# --------------------------------------------------------------------------- #
@serializable_retry
def create_order(conn, idempotency_key, customer_id, currency, lines):
    """Reserve all lines all-or-nothing and open an order.

    Idempotent by idempotency_key. The key row is claimed in this same
    transaction, before the effects, so a concurrent identical command blocks and
    then returns the cached response instead of reserving a second time. A line
    that cannot be reserved raises _OutOfStock, which rolls back the whole
    transaction: no partial hold, no order, and no cached rejection.
    """
    norm = _normalize_lines(lines)
    fp = _fingerprint(
        "create_order",
        str(customer_id),
        currency,
        [(l["line_no"], l["sku"], l["qty"], str(l["unit_price"]),
          str(l["discount"]), str(l["tax"])) for l in norm],
    )

    existing = conn.execute(
        "SELECT request_fingerprint, response FROM idempotency_keys WHERE key = %s",
        (idempotency_key,),
    ).fetchone()
    if existing is not None:
        if existing[0] != fp:
            raise IdempotencyConflict(
                f"key {idempotency_key!r} replayed with a different payload"
            )
        if existing[1] is not None:
            return existing[1]

    # Claim the key. A concurrent identical claim raises UniqueViolation, which
    # the retry wrapper turns into a retry that then returns the cached response.
    conn.execute(
        "INSERT INTO idempotency_keys (key, request_fingerprint) VALUES (%s, %s)",
        (idempotency_key, fp),
    )

    order_id = conn.execute(
        """INSERT INTO orders (customer_id, currency, total, status)
           VALUES (%s, %s, 0, 'created') RETURNING id""",
        (customer_id, currency),
    ).fetchone()[0]

    total = Decimal("0.00")
    for line in norm:
        reserved = conn.execute(
            """UPDATE inventory SET reserved = reserved + %s
               WHERE sku = %s AND on_hand - reserved >= %s
               RETURNING sku""",
            (line["qty"], line["sku"], line["qty"]),
        ).fetchone()
        if reserved is None:
            # Rolls back the whole transaction, including the holds taken so far
            # and the claimed idempotency key.
            raise _OutOfStock(line["sku"])

        line_total = line["unit_price"] * line["qty"] - line["discount"] + line["tax"]
        total += line_total
        conn.execute(
            """INSERT INTO order_lines
               (order_id, line_no, sku, qty, unit_price, discount, tax)
               VALUES (%s, %s, %s, %s, %s, %s, %s)""",
            (order_id, line["line_no"], line["sku"], line["qty"],
             line["unit_price"], line["discount"], line["tax"]),
        )
        conn.execute(
            """INSERT INTO reservations (id, sku, order_id, qty, state, expires_at)
               VALUES (%s, %s, %s, %s, 'held', now() + INTERVAL '15 minutes')""",
            (uuid.uuid4(), line["sku"], order_id, line["qty"]),
        )

    total = _money(total)
    conn.execute("UPDATE orders SET total = %s WHERE id = %s", (total, order_id))
    _advance_order(conn, order_id, None, "created", "order_service",
                   {"total": str(total), "currency": currency})
    _outbox(conn, "order", "order_created",
            {"order_id": str(order_id), "total": str(total), "currency": currency})

    response = {
        "status": "created",
        "order_id": str(order_id),
        "total": str(total),
        "currency": currency,
    }
    conn.execute(
        "UPDATE idempotency_keys SET response = %s WHERE key = %s",
        (Json(response), idempotency_key),
    )
    return response


# --------------------------------------------------------------------------- #
# capture_payment
# --------------------------------------------------------------------------- #
@serializable_retry
def capture_payment(conn, order_id, amount, currency, provider_event_id,
                    provider="demo-psp"):
    """Apply a verified capture webhook.

    Inbox dedupe is by (provider, provider_event_id). A capture that arrives
    without a prior authorization is still accepted (monotonic advance). A capture
    that arrives after the hold was released by expiry or cancellation records the
    financial outcome and requests exactly one compensating refund; it does not
    revive the released stock.
    """
    amount = _money(amount)

    claimed = conn.execute(
        """INSERT INTO payment_events (provider, provider_event_id, kind, provider_status_at)
           VALUES (%s, %s, 'capture', now())
           ON CONFLICT (provider, provider_event_id) DO NOTHING
           RETURNING provider_event_id""",
        (provider, provider_event_id),
    ).fetchone()
    if claimed is None:
        return {"status": "duplicate_ignored", "order_id": str(order_id)}

    order = conn.execute(
        "SELECT status FROM orders WHERE id = %s FOR UPDATE", (order_id,)
    ).fetchone()
    if order is None:
        raise OrderError(f"order {order_id} not found")
    order_status = order[0]

    pay = conn.execute(
        "SELECT id, state FROM payment_transactions WHERE order_id = %s FOR UPDATE",
        (order_id,),
    ).fetchone()
    if pay is None:
        payment_id = uuid.uuid4()
        conn.execute(
            """INSERT INTO payment_transactions
               (id, order_id, idempotency_key, state, amount, currency, provider_ref)
               VALUES (%s, %s, %s, 'initiated', %s, %s, %s)""",
            (payment_id, order_id, f"pay:{order_id}", amount, currency, provider_event_id),
        )
        pay_state = "initiated"
    else:
        payment_id, pay_state = pay

    conn.execute(
        "UPDATE payment_events SET payment_id = %s WHERE provider = %s AND provider_event_id = %s",
        (payment_id, provider, provider_event_id),
    )

    # Advance monotonically: initiated/authorized -> captured; never step back.
    if pay_state in ("initiated", "authorized"):
        conn.execute(
            "UPDATE payment_transactions SET state = 'captured' WHERE id = %s",
            (payment_id,),
        )

    held = conn.execute(
        "SELECT count(*) FROM reservations WHERE order_id = %s AND state = 'held'",
        (order_id,),
    ).fetchone()[0]

    if order_status == "created" and held > 0:
        # Normal path: allocate held stock and mark the order paid.
        conn.execute(
            "UPDATE reservations SET state = 'committed' WHERE order_id = %s AND state = 'held'",
            (order_id,),
        )
        _advance_order(conn, order_id, "created", "paid", "payment",
                       {"payment_id": str(payment_id), "amount": str(amount)})
        _outbox(conn, "payment", "payment_captured",
                {"order_id": str(order_id), "payment_id": str(payment_id),
                 "amount": str(amount)})
        return {"status": "captured", "order_id": str(order_id),
                "payment_id": str(payment_id)}

    # Late capture: the hold is gone (expired or cancelled) or the order already
    # moved on. Record the outcome and request one compensating refund.
    refund_id = _request_refund(conn, order_id, payment_id, amount, "late_capture")
    _audit(conn, order_id, "payment", "late_capture_refund_requested",
           {"payment_id": str(payment_id), "amount": str(amount), "refund_id": refund_id})
    _outbox(conn, "payment", "payment_captured_uncollectible",
            {"order_id": str(order_id), "payment_id": str(payment_id),
             "amount": str(amount), "refund_id": refund_id})
    return {"status": "captured_refund_requested", "order_id": str(order_id),
            "payment_id": str(payment_id), "refund_id": refund_id}


# --------------------------------------------------------------------------- #
# expire_reservation / cancel_order
# --------------------------------------------------------------------------- #
@serializable_retry
def expire_reservation(conn, order_id):
    """Release an unpaid hold exactly once. Idempotent and paid-safe.

    Paid orders have committed (not held) reservations, so there is nothing to
    release and the call is a no-op.
    """
    order = conn.execute(
        "SELECT status FROM orders WHERE id = %s FOR UPDATE", (order_id,)
    ).fetchone()
    if order is None:
        raise OrderError(f"order {order_id} not found")

    held = conn.execute(
        """SELECT id, sku, qty FROM reservations
           WHERE order_id = %s AND state = 'held' FOR UPDATE""",
        (order_id,),
    ).fetchall()
    if not held:
        return {"status": "noop", "order_id": str(order_id)}

    for res_id, sku, qty in held:
        conn.execute(
            "UPDATE inventory SET reserved = reserved - %s WHERE sku = %s", (qty, sku)
        )
        conn.execute(
            "UPDATE reservations SET state = 'expired' WHERE id = %s", (res_id,)
        )

    if order[0] == "created":
        _advance_order(conn, order_id, "created", "cancelled", "expiry",
                       {"reason": "reservation_expired", "released": len(held)})
    _outbox(conn, "order", "reservation_expired",
            {"order_id": str(order_id), "released": len(held)})
    return {"status": "expired", "order_id": str(order_id), "released": len(held)}


@serializable_retry
def cancel_order(conn, order_id):
    """Unpaid whole-order cancellation. Idempotent. Paid orders are out of scope."""
    order = conn.execute(
        "SELECT status FROM orders WHERE id = %s FOR UPDATE", (order_id,)
    ).fetchone()
    if order is None:
        raise OrderError(f"order {order_id} not found")
    if order[0] == "cancelled":
        return {"status": "noop", "order_id": str(order_id)}
    if order[0] != "created":
        return {"status": "cannot_cancel", "order_id": str(order_id),
                "current_state": order[0]}

    held = conn.execute(
        """SELECT id, sku, qty FROM reservations
           WHERE order_id = %s AND state = 'held' FOR UPDATE""",
        (order_id,),
    ).fetchall()
    for res_id, sku, qty in held:
        conn.execute(
            "UPDATE inventory SET reserved = reserved - %s WHERE sku = %s", (qty, sku)
        )
        conn.execute(
            "UPDATE reservations SET state = 'released' WHERE id = %s", (res_id,)
        )

    _advance_order(conn, order_id, "created", "cancelled", "order_service",
                   {"reason": "customer_cancel", "released": len(held)})
    _outbox(conn, "order", "order_cancelled",
            {"order_id": str(order_id), "released": len(held)})
    return {"status": "cancelled", "order_id": str(order_id), "released": len(held)}


# --------------------------------------------------------------------------- #
# ship
# --------------------------------------------------------------------------- #
@serializable_retry
def ship(conn, order_id, lines, idempotency_key):
    """Guarded per-line shipment, idempotent by idempotency_key.

    lines is a list of {"line_no": int, "qty": int}. Enforces cumulative shipped
    <= ordered per line (whole-order cancellation is the only cancel path, and a
    cancelled order cannot ship). Decrements both on_hand and reserved.
    """
    norm = [{"line_no": int(l["line_no"]), "qty": int(l["qty"])} for l in lines]
    fp = _fingerprint("ship", str(order_id),
                      sorted((l["line_no"], l["qty"]) for l in norm))

    existing = conn.execute(
        "SELECT request_fingerprint, response FROM idempotency_keys WHERE key = %s",
        (idempotency_key,),
    ).fetchone()
    if existing is not None:
        if existing[0] != fp:
            raise IdempotencyConflict(
                f"ship key {idempotency_key!r} replayed with a different payload"
            )
        if existing[1] is not None:
            return existing[1]
    conn.execute(
        "INSERT INTO idempotency_keys (key, request_fingerprint) VALUES (%s, %s)",
        (idempotency_key, fp),
    )

    order = conn.execute(
        "SELECT status FROM orders WHERE id = %s FOR UPDATE", (order_id,)
    ).fetchone()
    if order is None:
        raise OrderError(f"order {order_id} not found")
    if order[0] not in ("paid", "fulfilling"):
        raise ShipmentError(f"cannot ship an order in state {order[0]!r}")

    shipment_id = uuid.uuid4()
    conn.execute(
        "INSERT INTO shipments (id, order_id) VALUES (%s, %s)", (shipment_id, order_id)
    )

    for line in norm:
        ol = conn.execute(
            "SELECT sku, qty FROM order_lines WHERE order_id = %s AND line_no = %s",
            (order_id, line["line_no"]),
        ).fetchone()
        if ol is None:
            raise ShipmentError(f"order {order_id} has no line {line['line_no']}")
        sku, ordered = ol

        already = conn.execute(
            "SELECT COALESCE(SUM(qty), 0) FROM shipment_lines WHERE order_id = %s AND line_no = %s",
            (order_id, line["line_no"]),
        ).fetchone()[0]
        if already + line["qty"] > ordered:
            raise ShipmentError(
                f"line {line['line_no']}: shipped {already} + {line['qty']} exceeds ordered {ordered}"
            )

        decremented = conn.execute(
            """UPDATE inventory SET on_hand = on_hand - %s, reserved = reserved - %s
               WHERE sku = %s AND on_hand >= %s AND reserved >= %s
               RETURNING sku""",
            (line["qty"], line["qty"], sku, line["qty"], line["qty"]),
        ).fetchone()
        if decremented is None:
            raise ShipmentError(f"sku {sku}: insufficient on_hand/reserved to ship")

        conn.execute(
            """INSERT INTO shipment_lines (shipment_id, order_id, line_no, qty)
               VALUES (%s, %s, %s, %s)""",
            (shipment_id, order_id, line["line_no"], line["qty"]),
        )

    remaining = conn.execute(
        """SELECT COALESCE(SUM(ol.qty), 0)
                  - COALESCE((SELECT SUM(qty) FROM shipment_lines WHERE order_id = %s), 0)
           FROM order_lines ol WHERE ol.order_id = %s""",
        (order_id, order_id),
    ).fetchone()[0]
    new_status = "shipped" if remaining == 0 else "fulfilling"
    _advance_order(conn, order_id, order[0], new_status, "fulfillment",
                   {"shipment_id": str(shipment_id)})
    _outbox(conn, "order", "order_shipped",
            {"order_id": str(order_id), "shipment_id": str(shipment_id)})

    response = {"status": "shipped", "shipment_id": str(shipment_id),
                "order_status": new_status}
    conn.execute(
        "UPDATE idempotency_keys SET response = %s WHERE key = %s",
        (Json(response), idempotency_key),
    )
    return response


# --------------------------------------------------------------------------- #
# return_items
# --------------------------------------------------------------------------- #
@serializable_retry
def return_items(conn, order_id, lines, idempotency_key, resellable=True):
    """Inspected return, idempotent by idempotency_key.

    Enforces returned <= shipped per line. A resellable return restocks on_hand
    exactly once. Requests a refund for the returned goods value, bounded by the
    captured amount and the budget already reserved by pending refunds.
    """
    norm = [{"line_no": int(l["line_no"]), "qty": int(l["qty"])} for l in lines]
    fp = _fingerprint("return", str(order_id), bool(resellable),
                      sorted((l["line_no"], l["qty"]) for l in norm))

    existing = conn.execute(
        "SELECT request_fingerprint, response FROM idempotency_keys WHERE key = %s",
        (idempotency_key,),
    ).fetchone()
    if existing is not None:
        if existing[0] != fp:
            raise IdempotencyConflict(
                f"return key {idempotency_key!r} replayed with a different payload"
            )
        if existing[1] is not None:
            return existing[1]
    conn.execute(
        "INSERT INTO idempotency_keys (key, request_fingerprint) VALUES (%s, %s)",
        (idempotency_key, fp),
    )

    order = conn.execute(
        "SELECT status FROM orders WHERE id = %s FOR UPDATE", (order_id,)
    ).fetchone()
    if order is None:
        raise OrderError(f"order {order_id} not found")

    return_id = uuid.uuid4()
    conn.execute(
        "INSERT INTO returns (id, order_id) VALUES (%s, %s)", (return_id, order_id)
    )

    refund_value = Decimal("0.00")
    for line in norm:
        ol = conn.execute(
            "SELECT sku, unit_price FROM order_lines WHERE order_id = %s AND line_no = %s",
            (order_id, line["line_no"]),
        ).fetchone()
        if ol is None:
            raise ReturnError(f"order {order_id} has no line {line['line_no']}")
        sku, unit_price = ol

        shipped = conn.execute(
            "SELECT COALESCE(SUM(qty), 0) FROM shipment_lines WHERE order_id = %s AND line_no = %s",
            (order_id, line["line_no"]),
        ).fetchone()[0]
        returned = conn.execute(
            "SELECT COALESCE(SUM(qty), 0) FROM return_lines WHERE order_id = %s AND line_no = %s",
            (order_id, line["line_no"]),
        ).fetchone()[0]
        if returned + line["qty"] > shipped:
            raise ReturnError(
                f"line {line['line_no']}: returned {returned} + {line['qty']} exceeds shipped {shipped}"
            )

        conn.execute(
            """INSERT INTO return_lines (return_id, order_id, line_no, qty)
               VALUES (%s, %s, %s, %s)""",
            (return_id, order_id, line["line_no"], line["qty"]),
        )
        if resellable:
            conn.execute(
                "UPDATE inventory SET on_hand = on_hand + %s WHERE sku = %s",
                (line["qty"], sku),
            )
        refund_value += unit_price * line["qty"]

    refund_value = _money(refund_value)
    refund_id = None
    pay = _captured_payment(conn, order_id)
    if pay is not None and refund_value > 0:
        refund_id = _request_refund(conn, order_id, pay[0], refund_value, "return")

    total_shipped = conn.execute(
        "SELECT COALESCE(SUM(qty), 0) FROM shipment_lines WHERE order_id = %s",
        (order_id,),
    ).fetchone()[0]
    total_returned = conn.execute(
        "SELECT COALESCE(SUM(qty), 0) FROM return_lines WHERE order_id = %s",
        (order_id,),
    ).fetchone()[0]
    fully_returned = total_shipped > 0 and total_returned >= total_shipped

    if fully_returned and order[0] != "returned":
        _advance_order(conn, order_id, order[0], "returned", "returns",
                       {"return_id": str(return_id), "refund_id": refund_id})
    else:
        _audit(conn, order_id, "returns", "partial_return",
               {"return_id": str(return_id), "refund_id": refund_id})
    _outbox(conn, "order", "return_created",
            {"order_id": str(order_id), "return_id": str(return_id),
             "refund_id": refund_id, "refund_value": str(refund_value)})

    response = {"status": "returned" if fully_returned else "partial_returned",
                "return_id": str(return_id), "refund_id": refund_id,
                "refund_value": str(refund_value)}
    conn.execute(
        "UPDATE idempotency_keys SET response = %s WHERE key = %s",
        (Json(response), idempotency_key),
    )
    return response


# --------------------------------------------------------------------------- #
# Refund request / completion
# --------------------------------------------------------------------------- #
def _request_refund(conn, order_id, payment_id, amount, reason):
    """Reserve refund budget and emit a refund_requested intent.

    Budget rule: completed (refunded_amount) + pending (un-completed
    refund_requested intents) + this amount must not exceed the captured amount.
    Returns the refund operation id. Not decorated: always called inside a handler
    transaction.
    """
    amount = _money(amount)
    pay = conn.execute(
        "SELECT amount, refunded_amount, state FROM payment_transactions WHERE id = %s FOR UPDATE",
        (payment_id,),
    ).fetchone()
    if pay is None:
        raise RefundBudgetError(f"payment {payment_id} not found")
    captured = pay[0] if pay[2] in ("captured", "refunded") else Decimal("0.00")
    refunded = pay[1]

    pending = conn.execute(
        """SELECT COALESCE(SUM((payload->>'amount')::DECIMAL), 0)
           FROM outbox
           WHERE event_type = 'refund_requested'
             AND (payload->>'payment_id') = %s
             AND (payload->>'refund_id') NOT IN
                 (SELECT provider_event_id FROM payment_events WHERE kind = 'refund')""",
        (str(payment_id),),
    ).fetchone()[0]

    if refunded + pending + amount > captured:
        raise RefundBudgetError(
            f"refund {amount} exceeds budget: captured={captured} "
            f"refunded={refunded} pending={pending}"
        )

    refund_id = uuid.uuid4()
    _outbox(conn, "payment", "refund_requested",
            {"order_id": str(order_id), "payment_id": str(payment_id),
             "refund_id": str(refund_id), "amount": str(amount), "reason": reason})
    return str(refund_id)


@serializable_retry
def complete_refund(conn, refund_id, amount, provider="demo-psp"):
    """Apply a refund completion exactly once.

    Deduplicated by the persisted refund operation id (refund_id), recorded in
    payment_events, not only by a provider webhook id. A duplicate completion is a
    no-op and does not increment refunded_amount a second time.
    """
    amount = _money(amount)
    claimed = conn.execute(
        """INSERT INTO payment_events (provider, provider_event_id, kind, provider_status_at)
           VALUES (%s, %s, 'refund', now())
           ON CONFLICT (provider, provider_event_id) DO NOTHING
           RETURNING provider_event_id""",
        (provider, str(refund_id)),
    ).fetchone()
    if claimed is None:
        return {"status": "already_completed", "refund_id": str(refund_id)}

    row = conn.execute(
        """SELECT (payload->>'payment_id')::UUID FROM outbox
           WHERE event_type = 'refund_requested' AND (payload->>'refund_id') = %s
           LIMIT 1""",
        (str(refund_id),),
    ).fetchone()
    if row is None:
        raise RefundBudgetError(f"no refund request found for {refund_id}")
    payment_id = row[0]

    conn.execute(
        "UPDATE payment_events SET payment_id = %s WHERE provider = %s AND provider_event_id = %s",
        (payment_id, provider, str(refund_id)),
    )
    conn.execute(
        """UPDATE payment_transactions
           SET refunded_amount = refunded_amount + %s,
               state = CASE WHEN refunded_amount + %s >= amount THEN 'refunded' ELSE state END
           WHERE id = %s""",
        (amount, amount, payment_id),
    )
    return {"status": "refund_completed", "refund_id": str(refund_id),
            "payment_id": str(payment_id)}


# --------------------------------------------------------------------------- #
# Outbox relay
# --------------------------------------------------------------------------- #
@serializable_retry
def claim_outbox(conn, worker, limit=100):
    """Claim a batch of unpublished outbox rows for this worker.

    Uses FOR UPDATE SKIP LOCKED so parallel claimers get disjoint batches. Marks
    published_at in the same transaction. Returns the claimed rows.

    For HIGH volume, shard the outbox across buckets mapped to workers so each
    worker scans only its own bucket, which avoids all claimers contending on the
    same leading index rows. Bucketing is not implemented here; this reference
    stays within the single-counter scope.
    """
    rows = conn.execute(
        """SELECT id, aggregate, event_type, payload FROM outbox
           WHERE published_at IS NULL
           ORDER BY created_at
           LIMIT %s
           FOR UPDATE SKIP LOCKED""",
        (limit,),
    ).fetchall()
    ids = [r[0] for r in rows]
    if ids:
        conn.execute(
            "UPDATE outbox SET published_at = now() WHERE id = ANY(%s)", (ids,)
        )
    return rows
