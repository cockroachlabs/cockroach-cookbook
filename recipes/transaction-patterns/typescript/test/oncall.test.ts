import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import type pg from "pg";
import { runTransaction } from "../src/oncall.ts";
import { applySchema, connect, crowd, twoDoctors } from "../src/scenarios.ts";

let admin: pg.Client;

before(async () => {
  admin = await connect();
  await applySchema(admin);
});
after(() => admin.end());

test("READ COMMITTED allows write skew", async () => {
  const r = await twoDoctors("read-committed");
  assert.equal(r.abe[0], "granted");
  assert.equal(r.betty[0], "granted");
  assert.equal(r.onCall, 0);
});

test("SERIALIZABLE rejects the second writer", async () => {
  const r = await twoDoctors("serializable");
  assert.equal(r.abe[0], "granted");
  assert.deepEqual(r.betty, ["40001", 1]);
  assert.equal(r.onCall, 1);
});

test("the retry rereads and declines", async () => {
  const r = await twoDoctors("serializable-retry");
  assert.equal(r.abe[0], "granted");
  assert.deepEqual(r.betty, ["declined", 2]);
  assert.equal(r.onCall, 1);
});

test("FOR UPDATE keeps the rule at READ COMMITTED", async () => {
  const r = await twoDoctors("read-committed-for-update");
  assert.deepEqual(r.betty, ["granted", 1]);
  assert.deepEqual(r.abe, ["declined", 1]);
  assert.equal(r.onCall, 1);
});

for (const setup of ["serializable-retry", "read-committed-for-update"]) {
  test(`five doctors at once leave one on call (${setup})`, async () => {
    assert.deepEqual(await crowd(setup), [4, 1]);
  });
}

test("other errors are not retried", async () => {
  const client = await connect();
  const attempts: number[] = [];
  try {
    await assert.rejects(
      runTransaction(client, async (c, n) => {
        attempts.push(n);
        await c.query("SELECT 1 / 0");
      }),
      { code: "22012" },
    );
  } finally {
    await client.end();
  }
  assert.deepEqual(attempts, [1]);
});

test("gives up after maxRetries", async () => {
  const client = await connect();
  const attempts: number[] = [];
  try {
    await client.query("SET inject_retry_errors_enabled = true");
    await assert.rejects(
      runTransaction(
        client,
        async (c, n) => {
          attempts.push(n);
          await c.query("SELECT 1");
        },
        { maxRetries: 3, baseDelayMs: 1 },
      ),
      { code: "40001" },
    );
  } finally {
    await client.end();
  }
  assert.deepEqual(attempts, [1, 2, 3, 4]);
});
