// The races the demo prints and the tests check, the same in every language of this project.
import { readFile } from "node:fs/promises";
import pg from "pg";
import { requestLeave, runTransaction, type Isolation } from "./oncall.ts";

export const ABE = 1;
export const BETTY = 2;
const DEFAULT_URL = "postgresql://root@localhost:26257/txn_patterns?sslmode=disable";
const SCHEMA = new URL("../../schema.sql", import.meta.url);

// name -> isolation, lock with FOR UPDATE, retry on 40001
export const SETUPS: Record<string, { isolation: Isolation; lock: boolean; retry: boolean }> = {
  "read-committed": { isolation: "READ COMMITTED", lock: false, retry: false },
  serializable: { isolation: "SERIALIZABLE", lock: false, retry: false },
  "serializable-retry": { isolation: "SERIALIZABLE", lock: false, retry: true },
  "read-committed-for-update": { isolation: "READ COMMITTED", lock: true, retry: false },
};

export type Outcome = ["granted" | "declined" | "40001", number];

export async function connect(): Promise<pg.Client> {
  const client = new pg.Client({ connectionString: process.env.DATABASE_URL ?? DEFAULT_URL });
  await client.connect();
  return client;
}

export async function applySchema(client: pg.Client): Promise<void> {
  await client.query(await readFile(SCHEMA, "utf8"));
}

/** A day no other run uses, with every one of doctors on call. */
async function newDay(client: pg.Client, doctors: number[]): Promise<string> {
  const start = Date.UTC(2100, 0, 1);
  const days = Math.floor(Math.random() * 2_500_000);
  const day = new Date(start + days * 86_400_000).toISOString().slice(0, 10);
  for (const doctor of doctors) {
    await client.query("INSERT INTO schedules (day, doctor_id, on_call) VALUES ($1, $2, true)", [day, doctor]);
  }
  return day;
}

async function onCall(client: pg.Client, day: string): Promise<number> {
  const { rows } = await client.query("SELECT count(*) AS n FROM schedules WHERE day = $1 AND on_call", [day]);
  return Number(rows[0].n);
}

/** One doctor's request: ["granted" | "declined" | "40001", attempts]. */
export async function leave(
  client: pg.Client,
  day: string,
  doctor: number,
  setup: string,
  afterRead?: () => Promise<void>,
): Promise<Outcome> {
  const { isolation, lock, retry } = SETUPS[setup];
  let attempts = 0;
  try {
    const granted = await runTransaction(
      client,
      (c, attempt) => {
        attempts = attempt;
        return requestLeave(c, day, doctor, { lock, afterRead: attempt === 1 ? afterRead : undefined });
      },
      { isolation, maxRetries: retry ? 10 : 0, baseDelayMs: 10 },
    );
    return [granted ? "granted" : "declined", attempts];
  } catch (err) {
    if ((err as { code?: string }).code === "40001") return ["40001", attempts];
    throw err;
  }
}

/** Betty reads the schedule, then Abe's whole request runs, then Betty decides and writes. */
export async function twoDoctors(setup: string) {
  const [admin, betty, abe] = await Promise.all([connect(), connect(), connect()]);
  try {
    const day = await newDay(admin, [ABE, BETTY]);
    let abeRequest: Promise<Outcome> | undefined;
    const abeRequests = async () => {
      abeRequest = leave(abe, day, ABE, setup);
      // Returns at once, unless Abe is waiting for Betty's locks.
      await Promise.race([abeRequest, new Promise((resolve) => setTimeout(resolve, 1000))]);
    };
    const bettyOutcome = await leave(betty, day, BETTY, setup, abeRequests);
    return { abe: await abeRequest!, betty: bettyOutcome, onCall: await onCall(admin, day) };
  } finally {
    await Promise.all([admin.end(), betty.end(), abe.end()]);
  }
}

/** Every doctor asks for the same day off at once. Returns [granted, still on call]. */
export async function crowd(setup: string, doctors = 5): Promise<[number, number]> {
  const admin = await connect();
  try {
    const ids = Array.from({ length: doctors }, (_, i) => i + 1);
    const day = await newDay(admin, ids);
    const outcomes = await Promise.all(
      ids.map(async (doctor) => {
        const client = await connect();
        try {
          return (await leave(client, day, doctor, setup))[0];
        } finally {
          await client.end();
        }
      }),
    );
    return [outcomes.filter((o) => o === "granted").length, await onCall(admin, day)];
  } finally {
    await admin.end();
  }
}
