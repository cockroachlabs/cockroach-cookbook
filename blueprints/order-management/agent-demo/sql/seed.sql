-- Seed a hot SKU (one unit) and a normal SKU. Safe to run repeatedly.
INSERT INTO inventory (sku, on_hand) VALUES ('SKU-HOT', 1) ON CONFLICT (sku) DO NOTHING;
INSERT INTO inventory (sku, on_hand) VALUES ('SKU-1', 100) ON CONFLICT (sku) DO NOTHING;
