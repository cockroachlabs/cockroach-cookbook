import { Prisma } from "@prisma/client";
import { authenticate, type Caller } from "./auth";

export function json(body: unknown, status = 200): Response {
  return Response.json(body, { status });
}

// Wrap a route handler: authenticate, then map database errors to HTTP statuses.
export function route<P>(handler: (req: Request, caller: Caller, params: P) => Promise<Response>) {
  return async (req: Request, ctx: { params: Promise<P> }): Promise<Response> => {
    const caller = await authenticate(req);
    if (!caller) return json({ error: "unauthorized" }, 401);
    try {
      return await handler(req, caller, await ctx.params);
    } catch (err) {
      return errorResponse(err);
    }
  };
}

export function errorResponse(err: unknown): Response {
  if (err instanceof BadRequest) return json({ error: err.message }, 400);
  if (err instanceof Prisma.PrismaClientKnownRequestError) {
    if (err.code === "P2002") return json({ error: "already exists" }, 409); // unique violation
    if (err.code === "P2003") return json({ error: "not found" }, 404); // foreign key: parent missing in this tenant
    if (err.code === "P2025") return json({ error: "not found" }, 404);
  }
  const message = err instanceof Error ? err.message : String(err);
  // CockroachDB reports a CHECK violation as SQLSTATE 23514, "failed to satisfy CHECK constraint (...)".
  if (/23514|failed to satisfy CHECK constraint/.test(message)) return json({ error: "invalid value" }, 400);
  console.error(err);
  return json({ error: "internal error" }, 500);
}

export class BadRequest extends Error {}

export async function readJson(req: Request): Promise<Record<string, unknown>> {
  try {
    const body = await req.json();
    if (body && typeof body === "object" && !Array.isArray(body)) return body as Record<string, unknown>;
  } catch {
    // fall through
  }
  throw new BadRequest("body must be a JSON object");
}

export function requireString(body: Record<string, unknown>, field: string): string {
  const value = body[field];
  if (typeof value !== "string" || value.trim() === "") throw new BadRequest(`${field} is required`);
  return value.trim();
}
