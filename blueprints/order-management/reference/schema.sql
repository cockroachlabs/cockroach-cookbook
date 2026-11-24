-- Order Management reference schema for CockroachDB v26.2.7+ (LTS).
--
-- Scope: one merchant per database, USD, one full-capture payment attempt per
-- order, all-or-nothing initial reservation, split shipments, inspected returns,
-- unpaid whole-order cancellation. Single-counter reservation design: inventory
-- carries on_hand and reserved, and available is computed as on_hand - reserved.
-- This is NOT the stock-bucket design; there are no per-bucket rows here.
--
-- Money is DECIMAL(18,2) with an explicit CHAR(3) currency column. Entity keys
-- are random UUIDs so inserts spread across ranges and no single key homes a hot
-- stock row. Apply this file once against an empty database.

-- Inventory: single-counter reservation. available is derived and guarded so the
-- counters can never represent an oversell, even if application logic has a bug.
CREATE TABLE IF NOT EXISTS inventory (
    sku       STRING PRIMARY KEY,
    on_hand   INT NOT NULL DEFAULT 0 CHECK (on_hand >= 0),
    reserved  INT NOT NULL DEFAULT 0 CHECK (reserved >= 0),
    available INT AS (on_hand - reserved) STORED,
    CHECK (available >= 0)
);

-- Orders aggregate. status is value-checked here; the legal transition graph is
-- enforced by the handlers, not by this CHECK.
CREATE TABLE IF NOT EXISTS orders (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    customer_id UUID NOT NULL,
    status     STRING NOT NULL DEFAULT 'created'
        CHECK (status IN ('created','paid','fulfilling','shipped','delivered','cancelled','returned')),
    currency   CHAR(3) NOT NULL,
    total      DECIMAL(18,2) NOT NULL DEFAULT 0,
    version    INT NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    INDEX (customer_id)
);

-- Order lines carry the price snapshot taken at order time.
CREATE TABLE IF NOT EXISTS order_lines (
    order_id   UUID NOT NULL REFERENCES orders(id),
    line_no    INT NOT NULL,
    sku        STRING NOT NULL REFERENCES inventory(sku),
    qty        INT NOT NULL CHECK (qty > 0),
    unit_price DECIMAL(18,2) NOT NULL,
    discount   DECIMAL(18,2) NOT NULL DEFAULT 0,
    tax        DECIMAL(18,2) NOT NULL DEFAULT 0,
    PRIMARY KEY (order_id, line_no)
);

-- Per-order audit trail. seq is per order, not global across orders.
CREATE TABLE IF NOT EXISTS order_events (
    order_id    UUID NOT NULL REFERENCES orders(id),
    seq         INT NOT NULL,
    from_state  STRING,
    to_state    STRING NOT NULL,
    actor       STRING NOT NULL,
    payload     JSONB,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (order_id, seq)
);

-- Command idempotency. The fingerprint and cached response are written in the
-- same transaction as the business effect; this is not a separate in-progress
-- lease that commits on its own.
CREATE TABLE IF NOT EXISTS idempotency_keys (
    key                 STRING PRIMARY KEY,
    request_fingerprint STRING NOT NULL,
    response            JSONB,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Reservations: one per order line. held and committed reservations are the
-- "active" holds that the reserved counter represents.
CREATE TABLE IF NOT EXISTS reservations (
    id         UUID PRIMARY KEY,
    sku        STRING NOT NULL REFERENCES inventory(sku),
    order_id   UUID NOT NULL REFERENCES orders(id),
    qty        INT NOT NULL CHECK (qty > 0),
    state      STRING NOT NULL DEFAULT 'held'
        CHECK (state IN ('held','committed','released','expired')),
    expires_at TIMESTAMPTZ,
    INDEX (order_id),
    INDEX (sku, state)
);

-- One full-capture payment attempt per order. refunded_amount can never exceed
-- the captured amount.
CREATE TABLE IF NOT EXISTS payment_transactions (
    id              UUID PRIMARY KEY,
    order_id        UUID NOT NULL REFERENCES orders(id),
    idempotency_key STRING UNIQUE,
    state           STRING NOT NULL DEFAULT 'initiated'
        CHECK (state IN ('initiated','authorized','captured','failed','refunded')),
    amount          DECIMAL(18,2) NOT NULL,
    currency        CHAR(3) NOT NULL,
    refunded_amount DECIMAL(18,2) NOT NULL DEFAULT 0
        CHECK (refunded_amount >= 0 AND refunded_amount <= amount),
    provider_ref    STRING,
    INDEX (order_id)
);

-- Inbox for provider events (captures and refund completions). The composite
-- primary key deduplicates at-least-once provider delivery.
CREATE TABLE IF NOT EXISTS payment_events (
    provider           STRING NOT NULL,
    provider_event_id  STRING NOT NULL,
    payment_id         UUID,
    kind               STRING NOT NULL,
    provider_status_at TIMESTAMPTZ,
    received_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (provider, provider_event_id)
);

-- Fulfillment. Split shipments are modeled as multiple shipments per order.
CREATE TABLE IF NOT EXISTS shipments (
    id         UUID PRIMARY KEY,
    order_id   UUID NOT NULL REFERENCES orders(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    INDEX (order_id)
);

CREATE TABLE IF NOT EXISTS shipment_lines (
    shipment_id UUID NOT NULL REFERENCES shipments(id),
    order_id    UUID NOT NULL,
    line_no     INT NOT NULL,
    qty         INT NOT NULL CHECK (qty > 0),
    PRIMARY KEY (shipment_id, line_no),
    INDEX (order_id, line_no)
);

-- Inspected returns. A resellable return restocks on_hand.
CREATE TABLE IF NOT EXISTS returns (
    id         UUID PRIMARY KEY,
    order_id   UUID NOT NULL REFERENCES orders(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    INDEX (order_id)
);

CREATE TABLE IF NOT EXISTS return_lines (
    return_id UUID NOT NULL REFERENCES returns(id),
    order_id  UUID NOT NULL,
    line_no   INT NOT NULL,
    qty       INT NOT NULL CHECK (qty > 0),
    PRIMARY KEY (return_id, line_no),
    INDEX (order_id, line_no)
);

-- Transactional outbox. The business effect, its audit event, and the outbound
-- intent commit together. published_at NULL means unclaimed.
CREATE TABLE IF NOT EXISTS outbox (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    aggregate    STRING NOT NULL,
    event_type   STRING NOT NULL,
    payload      JSONB NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    published_at TIMESTAMPTZ,
    INDEX (published_at, created_at)
);
