-- Order Management schema (subset used by the Agent Kit scenarios).
-- Verified on CockroachDB v26.2.8. Safe to run repeatedly.

CREATE TABLE IF NOT EXISTS inventory (
  sku       STRING PRIMARY KEY,
  on_hand   INT NOT NULL CHECK (on_hand  >= 0),
  reserved  INT NOT NULL DEFAULT 0 CHECK (reserved >= 0),
  available INT AS (on_hand - reserved) STORED CHECK (available >= 0)
);

CREATE TABLE IF NOT EXISTS orders (
  id          UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
  customer_id UUID NOT NULL,
  status      STRING NOT NULL DEFAULT 'created'
              CHECK (status IN ('created','paid','fulfilling','shipped','delivered','cancelled','returned')),
  total       DECIMAL(18,2) NOT NULL DEFAULT 0,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS reservations (
  id         UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
  sku        STRING NOT NULL REFERENCES inventory(sku),
  order_id   UUID,
  qty        INT NOT NULL CHECK (qty > 0),
  state      STRING NOT NULL DEFAULT 'held' CHECK (state IN ('held','committed','released','expired')),
  expires_at TIMESTAMPTZ NOT NULL DEFAULT now() + INTERVAL '15 minutes'
);

CREATE TABLE IF NOT EXISTS idempotency_keys (
  key                 STRING PRIMARY KEY,
  request_fingerprint STRING NOT NULL,
  response            JSONB,
  created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS payment_transactions (
  id              UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
  order_id        UUID,
  idempotency_key STRING NOT NULL UNIQUE,
  state           STRING NOT NULL DEFAULT 'initiated'
                  CHECK (state IN ('initiated','authorized','captured','failed','refunded')),
  amount          DECIMAL(18,2) NOT NULL,
  refunded_amount DECIMAL(18,2) NOT NULL DEFAULT 0 CHECK (refunded_amount >= 0 AND refunded_amount <= amount)
);

CREATE TABLE IF NOT EXISTS payment_events (
  provider           STRING NOT NULL,
  provider_event_id  STRING NOT NULL,
  payment_id         UUID NOT NULL,
  kind               STRING NOT NULL,
  received_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (provider, provider_event_id)
);
