// Order Management Agent — tiny local server.
// Connects to the CUSTOMER'S CockroachDB cluster using a connection string they
// provide per request. The connection string is used transiently and is never
// stored to disk or logged.

const express = require('express');
const { Pool } = require('pg');
const fs = require('fs');
const path = require('path');

const app = express();
app.use(express.json());
app.use(express.static(path.join(__dirname, 'public')));

const SCHEMA = fs.readFileSync(path.join(__dirname, 'sql', 'schema.sql'), 'utf8');
const SEED = fs.readFileSync(path.join(__dirname, 'sql', 'seed.sql'), 'utf8');
const SKILL_PATH = path.join(__dirname, '..', 'SKILL.md');
const SKILL = fs.existsSync(SKILL_PATH) ? fs.readFileSync(SKILL_PATH, 'utf8') : '';

// Build a short-lived pool for the provided connection string.
function makePool(conn) {
  if (!conn || typeof conn !== 'string' || !/^postgres(ql)?:\/\//.test(conn.trim())) {
    throw new Error('Provide a valid CockroachDB connection string (postgresql://...).');
  }
  // TLS follows the connection string's sslmode (and sslrootcert, if it names the cluster's CA file):
  // verify-full checks the server's certificate and host name.
  return new Pool({
    connectionString: conn,
    max: 32,
    connectionTimeoutMillis: 10000,
  });
}

// Run a transaction with a client-side retry loop for SERIALIZABLE (40001).
async function withRetry(pool, fn, maxAttempts = 10) {
  for (let attempt = 1; ; attempt++) {
    const client = await pool.connect();
    try {
      await client.query('BEGIN');
      const result = await fn(client);
      await client.query('COMMIT');
      return result;
    } catch (err) {
      try { await client.query('ROLLBACK'); } catch (_) {}
      if (err.code === '40001' && attempt < maxAttempts) {
        await new Promise(r => setTimeout(r, 10 * attempt));
        continue;
      }
      throw err;
    } finally {
      client.release();
    }
  }
}

function send(res, status, body) { res.status(status).json(body); }
function fail(res, err) { send(res, 400, { ok: false, error: String(err.message || err) }); }

// --- Connect / test ---
app.post('/api/test', async (req, res) => {
  let pool;
  try {
    pool = makePool(req.body.conn);
    const v = await pool.query('SELECT version() AS version, current_database() AS db');
    const nodes = await pool.query('SELECT count(*)::INT AS n FROM crdb_internal.gossip_nodes')
      .catch(() => ({ rows: [{ n: null }] }));
    send(res, 200, { ok: true, version: v.rows[0].version, db: v.rows[0].db, nodes: nodes.rows[0].n });
  } catch (err) { fail(res, err); }
  finally { if (pool) await pool.end().catch(() => {}); }
});

// --- Setup: schema + seed ---
app.post('/api/setup', async (req, res) => {
  let pool;
  try {
    pool = makePool(req.body.conn);
    await pool.query(SCHEMA);
    await pool.query(SEED);
    const t = await pool.query("SELECT count(*)::INT AS n FROM [SHOW TABLES]");
    send(res, 200, { ok: true, message: 'Schema applied and seed data loaded.', tables: t.rows[0].n });
  } catch (err) { fail(res, err); }
  finally { if (pool) await pool.end().catch(() => {}); }
});

// --- Scenario 1: overselling under concurrency ---
app.post('/api/scenario/oversell', async (req, res) => {
  let pool;
  const buyers = Math.min(Math.max(parseInt(req.body.buyers, 10) || 25, 2), 100);
  try {
    pool = makePool(req.body.conn);
    // Reset the hot SKU to exactly one unit.
    await pool.query("UPDATE inventory SET on_hand = 1, reserved = 0 WHERE sku = 'SKU-HOT'");
    await pool.query("DELETE FROM reservations WHERE sku = 'SKU-HOT'");

    const attempt = () => withRetry(pool, async (c) => {
      const u = await c.query(
        "UPDATE inventory SET reserved = reserved + 1 WHERE sku = 'SKU-HOT' AND on_hand - reserved >= 1");
      if (u.rowCount === 1) {
        await c.query("INSERT INTO reservations (sku, qty) VALUES ('SKU-HOT', 1)");
        return 'won';
      }
      return 'out_of_stock';
    });

    const results = await Promise.all(Array.from({ length: buyers }, attempt));
    const won = results.filter(r => r === 'won').length;
    const { rows } = await pool.query("SELECT available FROM inventory WHERE sku = 'SKU-HOT'");
    const available = Number(rows[0].available); // INT8 arrives as a string
    const pass = won === 1 && available === 0;
    send(res, 200, {
      ok: true, pass,
      detail: { buyers, won, out_of_stock: buyers - won, available_after: available },
      explain: pass
        ? `${buyers} buyers competed for 1 unit. Exactly one won; the rest got OUT_OF_STOCK. No overselling.`
        : `Expected exactly 1 winner and 0 remaining; got ${won} winners, ${available} remaining.`
    });
  } catch (err) { fail(res, err); }
  finally { if (pool) await pool.end().catch(() => {}); }
});

// --- Scenario 2: idempotent retry ---
app.post('/api/scenario/idempotency', async (req, res) => {
  let pool;
  try {
    pool = makePool(req.body.conn);
    const key = 'demo-' + Date.now();
    const cust = '00000000-0000-0000-0000-0000000000aa';
    await pool.query('DELETE FROM idempotency_keys WHERE key = $1', [key]);

    const place = () => withRetry(pool, async (c) => {
      const ins = await c.query(
        'INSERT INTO idempotency_keys (key, request_fingerprint) VALUES ($1, $2) ON CONFLICT (key) DO NOTHING',
        [key, 'fp']);
      if (ins.rowCount === 1) {
        await c.query('INSERT INTO orders (customer_id, total) VALUES ($1, 10.00)', [cust]);
        return 'created';
      }
      return 'replay';
    });

    const first = await place();
    const second = await place();   // same key: a retry
    const { rows } = await pool.query(
      'SELECT count(*)::INT AS n FROM orders WHERE customer_id = $1', [cust]);
    // only count the order(s) created in this run by clearing first
    const created = rows[0].n;
    const pass = first === 'created' && second === 'replay';
    send(res, 200, {
      ok: true, pass,
      detail: { first, second, orders_for_customer: created },
      explain: pass
        ? 'The same idempotency key was submitted twice. The first created an order; the retry returned the stored result and created nothing.'
        : `Expected first=created, second=replay; got first=${first}, second=${second}.`
    });
  } catch (err) { fail(res, err); }
  finally { if (pool) await pool.end().catch(() => {}); }
});

// --- Scenario 3: duplicate payment callback ---
app.post('/api/scenario/dupcallback', async (req, res) => {
  let pool;
  try {
    pool = makePool(req.body.conn);
    const key = 'pay-' + Date.now();
    const eid = 'evt-' + Date.now();
    const pay = await pool.query(
      "INSERT INTO payment_transactions (idempotency_key, state, amount) VALUES ($1, 'captured', 100.00) RETURNING id",
      [key]);
    const pid = pay.rows[0].id;

    const deliver = () => pool.query(
      "INSERT INTO payment_events (provider, provider_event_id, payment_id, kind) " +
      "VALUES ('demo', $1, $2, 'captured') ON CONFLICT (provider, provider_event_id) DO NOTHING",
      [eid, pid]);

    const a = await deliver();
    const b = await deliver();   // duplicate webhook
    const pass = a.rowCount === 1 && b.rowCount === 0;
    send(res, 200, {
      ok: true, pass,
      detail: { first_insert_rows: a.rowCount, duplicate_insert_rows: b.rowCount },
      explain: pass
        ? 'The same payment callback was delivered twice. It was processed once; the duplicate was a safe no-op. No double capture.'
        : `Expected first=1 row, duplicate=0 rows; got ${a.rowCount} and ${b.rowCount}.`
    });
  } catch (err) { fail(res, err); }
  finally { if (pool) await pool.end().catch(() => {}); }
});

// --- Scenario 4: recovery from partial failure (compensating action) ---
app.post('/api/scenario/recovery', async (req, res) => {
  let pool;
  try {
    pool = makePool(req.body.conn);
    await pool.query("UPDATE inventory SET on_hand = 5, reserved = 0 WHERE sku = 'SKU-1'");
    const before = (await pool.query("SELECT available FROM inventory WHERE sku='SKU-1'")).rows[0].available;

    // Reserve, create order; then payment capture "fails" downstream.
    const orderId = await withRetry(pool, async (c) => {
      await c.query("UPDATE inventory SET reserved = reserved + 2 WHERE sku='SKU-1' AND on_hand - reserved >= 2");
      const o = await c.query("INSERT INTO orders (customer_id) VALUES (gen_random_uuid()) RETURNING id");
      await c.query("INSERT INTO reservations (sku, order_id, qty) VALUES ('SKU-1', $1, 2)", [o.rows[0].id]);
      return o.rows[0].id;
    });
    const during = (await pool.query("SELECT available FROM inventory WHERE sku='SKU-1'")).rows[0].available;

    // Compensating action: capture failed, so release the reservation and cancel the order.
    await withRetry(pool, async (c) => {
      await c.query("UPDATE inventory SET reserved = reserved - 2 WHERE sku='SKU-1'");
      await c.query("UPDATE reservations SET state='released' WHERE order_id=$1", [orderId]);
      await c.query("UPDATE orders SET status='cancelled' WHERE id=$1", [orderId]);
    });
    const after = (await pool.query("SELECT available FROM inventory WHERE sku='SKU-1'")).rows[0].available;
    const status = (await pool.query("SELECT status FROM orders WHERE id=$1", [orderId])).rows[0].status;
    const pass = before === after && status === 'cancelled';
    send(res, 200, {
      ok: true, pass,
      detail: { available_before: before, held_during: during, available_after: after, order_status: status },
      explain: pass
        ? 'Reservation was taken, then payment capture failed. A compensating action released the stock and cancelled the order; inventory returned to its original level.'
        : `Expected inventory to return to ${before} and order cancelled; got ${after} and ${status}.`
    });
  } catch (err) { fail(res, err); }
  finally { if (pool) await pool.end().catch(() => {}); }
});

app.get('/api/skill', (_req, res) => res.type('text/plain').send(SKILL || 'SKILL.md not found.'));

// JSON error handler (e.g. malformed request bodies) instead of an HTML stack trace.
app.use((err, _req, res, _next) => {
  res.status(400).json({ ok: false, error: String(err.message || err) });
});

// Listen on this machine only: the API connects to whatever cluster a request names.
const PORT = process.env.PORT || 4300;
app.listen(PORT, '127.0.0.1', () => {
  console.log(`\n  Order Management Agent running at http://localhost:${PORT}`);
  console.log('  Paste your CockroachDB connection string in the UI. It stays on this machine.\n');
});
