import { randomUUID } from "node:crypto";
import type { Caller } from "./auth";
import { newApiKey } from "./auth";
import { withTenant } from "./db";
import { BadRequest } from "./http";

const STATUSES = ["todo", "doing", "done"] as const;
export type Status = (typeof STATUSES)[number];

// Create a tenant, its owner and the owner's first API key in one transaction.
// The tenant id is generated here so the transaction can run as that tenant from
// its first statement.
export async function signup(orgName: string, email: string) {
  const tenantId = randomUUID();
  const { key, hash } = newApiKey();
  const userId = await withTenant(tenantId, async (tx) => {
    await tx.tenant.create({ data: { id: tenantId, name: orgName } });
    const user = await tx.user.upsert({ where: { email }, update: {}, create: { email }, select: { id: true } });
    await tx.membership.create({ data: { tenantId, userId: user.id, role: "owner" } });
    await tx.apiKey.create({ data: { keyHash: hash, tenantId, userId: user.id } });
    return user.id;
  });
  return { tenantId, userId, apiKey: key };
}

export function listProjects(caller: Caller) {
  return withTenant(caller.tenantId, (tx) =>
    tx.project.findMany({ orderBy: { createdAt: "asc" }, select: { id: true, name: true, createdAt: true } }),
  );
}

export function createProject(caller: Caller, name: string) {
  return withTenant(caller.tenantId, (tx) =>
    tx.project.create({ data: { tenantId: caller.tenantId, name }, select: { id: true, name: true, createdAt: true } }),
  );
}

export function listTasks(caller: Caller, projectId: string) {
  return withTenant(caller.tenantId, (tx) =>
    tx.task.findMany({
      where: { projectId },
      orderBy: { createdAt: "asc" },
      select: { id: true, projectId: true, title: true, status: true, version: true },
    }),
  );
}

// The composite foreign key (tenant_id, project_id) -> projects (tenant_id, id) means a
// task can only point at a project in its own tenant, even though foreign key checks
// themselves bypass row-level security.
export function createTask(caller: Caller, projectId: string, title: string) {
  return withTenant(caller.tenantId, (tx) =>
    tx.task.create({
      data: { tenantId: caller.tenantId, projectId, title },
      select: { id: true, projectId: true, title: true, status: true, version: true },
    }),
  );
}

export async function updateTaskStatus(caller: Caller, taskId: string, status: string) {
  if (!STATUSES.includes(status as Status)) throw new BadRequest(`status must be one of ${STATUSES.join(", ")}`);
  return withTenant(caller.tenantId, (tx) =>
    tx.task.update({
      where: { tenantId_id: { tenantId: caller.tenantId, id: taskId } },
      data: { status, version: { increment: 1 }, updatedAt: new Date() },
      select: { id: true, projectId: true, title: true, status: true, version: true },
    }),
  );
}
