-- Cross-table accounting checks for the Order Management reference.
--
-- Every query below must return ZERO rows against a consistent database. Any row
-- returned names an invariant that has been violated. Run after the test suite,
-- or on a live database, with:
--
--   cockroach sql --url "$DATABASE_URL" -f verification.sql
--
-- A row shown means a check FAILED.

-- 1. Reserved counter integrity.
--    reserved must equal the active (held + committed) reservation quantity for
--    the sku, minus what has already shipped (shipping decrements reserved while
--    the committed reservation row remains).
WITH res AS (
    SELECT sku, SUM(qty) AS q
    FROM reservations
    WHERE state IN ('held', 'committed')
    GROUP BY sku
),
shp AS (
    SELECT ol.sku, SUM(sl.qty) AS q
    FROM shipment_lines sl
    JOIN order_lines ol ON ol.order_id = sl.order_id AND ol.line_no = sl.line_no
    GROUP BY ol.sku
)
SELECT i.sku,
       i.reserved                                        AS reserved_counter,
       COALESCE(res.q, 0) - COALESCE(shp.q, 0)           AS reserved_expected
FROM inventory i
LEFT JOIN res ON res.sku = i.sku
LEFT JOIN shp ON shp.sku = i.sku
WHERE i.reserved <> COALESCE(res.q, 0) - COALESCE(shp.q, 0);

-- 2. Counter bounds: reserved within [0, on_hand], on_hand non-negative.
SELECT sku, on_hand, reserved
FROM inventory
WHERE reserved < 0 OR on_hand < 0 OR reserved > on_hand;

-- 3. Every order has at least one audit event.
SELECT o.id
FROM orders o
LEFT JOIN order_events e ON e.order_id = o.id
WHERE e.order_id IS NULL;

-- 4. Shipped quantity never exceeds ordered quantity per line.
SELECT sl.order_id, sl.line_no, ol.qty AS ordered, SUM(sl.qty) AS shipped
FROM shipment_lines sl
JOIN order_lines ol ON ol.order_id = sl.order_id AND ol.line_no = sl.line_no
GROUP BY sl.order_id, sl.line_no, ol.qty
HAVING SUM(sl.qty) > ol.qty;

-- 5. Returned quantity never exceeds shipped quantity per line.
WITH shp AS (
    SELECT order_id, line_no, SUM(qty) AS q FROM shipment_lines GROUP BY order_id, line_no
),
ret AS (
    SELECT order_id, line_no, SUM(qty) AS q FROM return_lines GROUP BY order_id, line_no
)
SELECT r.order_id, r.line_no, COALESCE(s.q, 0) AS shipped, r.q AS returned
FROM ret r
LEFT JOIN shp s ON s.order_id = r.order_id AND s.line_no = r.line_no
WHERE r.q > COALESCE(s.q, 0);

-- 6. Refunded amount never exceeds the captured amount.
SELECT id, amount, refunded_amount
FROM payment_transactions
WHERE refunded_amount < 0 OR refunded_amount > amount;

-- 7. Pending plus completed refunds never exceed the captured amount.
--    Pending = refund_requested intents whose refund_id has no completion event.
WITH pending AS (
    SELECT (payload->>'payment_id')::UUID AS payment_id,
           SUM((payload->>'amount')::DECIMAL) AS pending
    FROM outbox
    WHERE event_type = 'refund_requested'
      AND (payload->>'refund_id') NOT IN
          (SELECT provider_event_id FROM payment_events WHERE kind = 'refund')
    GROUP BY 1
)
SELECT p.id, p.amount AS captured, p.refunded_amount, COALESCE(pd.pending, 0) AS pending
FROM payment_transactions p
LEFT JOIN pending pd ON pd.payment_id = p.id
WHERE p.state IN ('captured', 'refunded')
  AND p.refunded_amount + COALESCE(pd.pending, 0) > p.amount;

-- 8. Order total equals the sum of its line amounts.
WITH t AS (
    SELECT order_id, SUM(unit_price * qty - discount + tax) AS total
    FROM order_lines
    GROUP BY order_id
)
SELECT o.id, o.total, COALESCE(t.total, 0) AS lines_total
FROM orders o
LEFT JOIN t ON t.order_id = o.id
WHERE o.total <> COALESCE(t.total, 0);
