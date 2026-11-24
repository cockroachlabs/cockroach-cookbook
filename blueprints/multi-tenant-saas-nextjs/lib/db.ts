import { Prisma, PrismaClient } from "@prisma/client";

// One client per process. Next.js reloads modules in development, so keep it on globalThis.
const globalForPrisma = globalThis as unknown as { prisma?: PrismaClient };
export const prisma = globalForPrisma.prisma ?? new PrismaClient();
if (process.env.NODE_ENV !== "production") globalForPrisma.prisma = prisma;

export type Tx = Prisma.TransactionClient;

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

// CockroachDB runs every transaction at SERIALIZABLE isolation by default. When two
// transactions conflict, one is aborted with SQLSTATE 40001 and the client retries it.
// Prisma reports that abort as P2034.
export function isRetryable(err: unknown): boolean {
  if (err instanceof Prisma.PrismaClientKnownRequestError) {
    if (err.code === "P2034") return true;
    // Raw queries surface the database error as P2010 with the SQLSTATE in meta.
    if (err.code === "P2010" && JSON.stringify(err.meta ?? {}).includes("40001")) return true;
  }
  return err instanceof Error && /\b40001\b|restart transaction/.test(err.message);
}

export interface RetryOptions {
  maxAttempts?: number;
  baseDelayMs?: number;
  maxDelayMs?: number;
  onRetry?: (attempt: number, err: unknown) => void;
}

// Run fn in a transaction, retrying the whole transaction on a 40001 with
// exponential backoff and full jitter. fn must have no side effects outside the
// database: it may run more than once.
export async function transaction<T>(fn: (tx: Tx) => Promise<T>, opts: RetryOptions = {}): Promise<T> {
  const { maxAttempts = 6, baseDelayMs = 20, maxDelayMs = 2000, onRetry } = opts;
  for (let attempt = 1; ; attempt++) {
    try {
      return await prisma.$transaction(fn, { maxWait: 5000, timeout: 10000 });
    } catch (err) {
      if (!isRetryable(err) || attempt >= maxAttempts) throw err;
      onRetry?.(attempt, err);
      const ceiling = Math.min(maxDelayMs, baseDelayMs * 2 ** attempt);
      await new Promise((resolve) => setTimeout(resolve, Math.random() * ceiling));
    }
  }
}

// Run fn as tenantId. The first statement sets the tenant for this transaction only
// (is_local = true), so a pooled connection never carries it into the next request.
// The row-level security policies read it back through current_tenant_id().
export async function withTenant<T>(tenantId: string, fn: (tx: Tx) => Promise<T>, opts?: RetryOptions): Promise<T> {
  if (!UUID.test(tenantId)) throw new Error("withTenant: tenantId must be a lowercase UUID");
  return transaction(async (tx) => {
    await tx.$queryRaw`SELECT set_config('application_name', ${"tenant:" + tenantId}, true)`;
    return fn(tx);
  }, opts);
}
