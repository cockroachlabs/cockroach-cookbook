-- Minimal seed data for the Order Management reference.
--
-- SKU-HOT: a hot SKU with exactly 1 unit. Used by the concurrency test where N
--          buyers contend for a single unit.
-- SKU-1:   a normal SKU with 100 units. Used by the lifecycle and bound tests.
--
-- Idempotent: re-running resets the counters to the seed state.

INSERT INTO inventory (sku, on_hand, reserved) VALUES
    ('SKU-HOT', 1, 0),
    ('SKU-1', 100, 0)
ON CONFLICT (sku) DO UPDATE
    SET on_hand = excluded.on_hand,
        reserved = 0;
