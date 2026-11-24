// Request leave on CockroachDB without breaking the on-call rule.
import type { ClientBase } from "pg";

export type Isolation = "SERIALIZABLE" | "READ COMMITTED";

export interface RetryOptions {
  isolation?: Isolation;
  maxRetries?: number;
  baseDelayMs?: number;
  maxDelayMs?: number;
}

/**
 * Run fn(client, attempt) in one transaction; on SQLSTATE 40001, run it again from the start.
 * fn may only change the database, because it can run more than once. Any other error,
 * including 40003 (the commit's result is unknown), is thrown at once.
 */
export async function runTransaction<T>(
  client: ClientBase,
  fn: (client: ClientBase, attempt: number) => Promise<T>,
  { isolation = "SERIALIZABLE", maxRetries = 10, baseDelayMs = 100, maxDelayMs = 3000 }: RetryOptions = {},
): Promise<T> {
  for (let attempt = 1; ; attempt++) {
    await client.query(`BEGIN ISOLATION LEVEL ${isolation}`);
    try {
      const result = await fn(client, attempt);
      await client.query("COMMIT");
      return result;
    } catch (err) {
      await client.query("ROLLBACK").catch(() => {});
      if ((err as { code?: string }).code !== "40001" || attempt > maxRetries) throw err;
      const delay = Math.min(maxDelayMs, baseDelayMs * 2 ** (attempt - 1));
      await new Promise((resolve) => setTimeout(resolve, delay + Math.random() * baseDelayMs));
    }
  }
}

/**
 * Take doctorId off call on day if another doctor stays on call. Returns true if granted.
 * lock: true reads the day's rows with FOR UPDATE, which READ COMMITTED needs to keep the rule.
 * afterRead, if given, runs between the read and the write: the demo and tests use it to
 * start the other doctor's request at exactly that moment.
 */
export async function requestLeave(
  client: ClientBase,
  day: string,
  doctorId: number,
  { lock = false, afterRead }: { lock?: boolean; afterRead?: () => Promise<void> } = {},
): Promise<boolean> {
  let sql = "SELECT doctor_id, on_call FROM schedules WHERE day = $1 ORDER BY doctor_id";
  if (lock) sql += " FOR UPDATE";
  const { rows } = await client.query<{ doctor_id: string | number; on_call: boolean }>(sql, [day]);
  // INT is 64-bit on CockroachDB, and node-postgres returns 64-bit integers as strings.
  const onCall = new Set(rows.filter((r) => r.on_call).map((r) => Number(r.doctor_id)));
  if (afterRead) await afterRead();
  if (!onCall.has(doctorId) || onCall.size < 2) return false;
  await client.query("UPDATE schedules SET on_call = false WHERE day = $1 AND doctor_id = $2", [day, doctorId]);
  return true;
}
