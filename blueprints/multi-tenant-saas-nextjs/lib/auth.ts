import { createHash, randomBytes } from "node:crypto";
import { prisma } from "./db";

export interface Caller {
  tenantId: string;
  userId: string;
}

// API keys are shown once at creation; only their SHA-256 hash is stored.
export function newApiKey(): { key: string; hash: Uint8Array<ArrayBuffer> } {
  const key = "sk_" + randomBytes(24).toString("base64url");
  return { key, hash: hashKey(key) };
}

export function hashKey(key: string): Uint8Array<ArrayBuffer> {
  return Uint8Array.from(createHash("sha256").update(key).digest());
}

// Resolve "Authorization: Bearer sk_..." to a tenant and user. api_keys is not
// tenant-scoped (the tenant isn't known until the key is looked up), so this is
// the one query that runs outside withTenant. Swap in your own identity provider
// here; the rest of the app only needs { tenantId, userId }.
export async function authenticate(req: Request): Promise<Caller | null> {
  const header = req.headers.get("authorization") ?? "";
  const match = /^Bearer (sk_[A-Za-z0-9_-]{32})$/.exec(header);
  if (!match) return null;
  const row = await prisma.apiKey.findUnique({
    where: { keyHash: hashKey(match[1]) },
    select: { tenantId: true, userId: true },
  });
  return row;
}
