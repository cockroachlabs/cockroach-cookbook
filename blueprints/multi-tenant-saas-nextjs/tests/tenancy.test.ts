import { Prisma } from "@prisma/client";
import { afterAll, describe, expect, it } from "vitest";
import { prisma, transaction, withTenant } from "@/lib/db";
import { createProject, createTask, listProjects, listTasks, signup, updateTaskStatus } from "@/lib/service";

afterAll(() => prisma.$disconnect());

const unique = () => Math.random().toString(36).slice(2, 10);

async function twoTenants() {
  const a = await signup(`Acme ${unique()}`, `owner-${unique()}@example.com`);
  const b = await signup(`Globex ${unique()}`, `owner-${unique()}@example.org`);
  return { a, b };
}

describe("tenant isolation with row-level security", () => {
  it("each tenant sees only its own projects", async () => {
    const { a, b } = await twoTenants();
    await createProject(a, "Roadmap");
    await createProject(a, "Billing");
    await createProject(b, "Onboarding");

    expect((await listProjects(a)).map((p) => p.name)).toEqual(["Roadmap", "Billing"]);
    expect((await listProjects(b)).map((p) => p.name)).toEqual(["Onboarding"]);
  });

  it("a query with no tenant set returns no tenant rows", async () => {
    const { a } = await twoTenants();
    await createProject(a, "Roadmap");
    // Outside withTenant, current_tenant_id() is NULL and the policy matches nothing.
    expect(await prisma.project.count()).toBe(0);
    expect(await prisma.task.count()).toBe(0);
  });

  it("the database refuses a row written for another tenant", async () => {
    const { a, b } = await twoTenants();
    const attempt = withTenant(a.tenantId, (tx) =>
      tx.$executeRaw`INSERT INTO projects (tenant_id, name) VALUES (${b.tenantId}::UUID, 'Planted')`,
    );
    await expect(attempt).rejects.toThrow(/row-level security policy/);
    expect(await listProjects(b)).toEqual([]);
  });

  it("a task can't point at another tenant's project", async () => {
    const { a, b } = await twoTenants();
    const project = await createProject(a, "Roadmap");
    // The composite foreign key includes tenant_id, so (b, a's project) has no parent.
    const attempt = createTask(b, project.id, "Planted task");
    await expect(attempt).rejects.toMatchObject({ code: "P2003" });
    expect(await listTasks(a, project.id)).toEqual([]);
  });

  it("names are unique per tenant, not across tenants", async () => {
    const { a, b } = await twoTenants();
    await createProject(a, "Roadmap");
    await createProject(b, "Roadmap");
    await expect(createProject(a, "Roadmap")).rejects.toMatchObject({ code: "P2002" });
  });

  it("the tenant setting never leaks to the next transaction on a pooled connection", async () => {
    const { a } = await twoTenants();
    await createProject(a, "Roadmap");
    for (let i = 0; i < 5; i++) {
      const rows = await transaction((tx) => tx.$queryRaw<{ t: string | null }[]>`SELECT current_tenant_id()::STRING AS t`);
      expect(rows[0].t).toBeNull();
    }
  });
});

describe("rules the database enforces", () => {
  it("rejects a status outside the CHECK constraint", async () => {
    const { a } = await twoTenants();
    const project = await createProject(a, "Roadmap");
    const task = await createTask(a, project.id, "Write the spec");
    await expect(updateTaskStatus(a, task.id, "blocked")).rejects.toThrow(/status must be one of/);
    const raw = withTenant(a.tenantId, (tx) => tx.$executeRaw`UPDATE tasks SET status = 'blocked' WHERE id = ${task.id}::UUID`);
    await expect(raw).rejects.toThrow(/failed to satisfy CHECK constraint/);
  });
});

describe("transaction retries", () => {
  it("concurrent read-modify-write transactions all land, retried on 40001", async () => {
    const { a } = await twoTenants();
    const project = await createProject(a, "Roadmap");
    const task = await createTask(a, project.id, "Hot row");
    let retries = 0;
    const workers = 20;

    await Promise.all(
      Array.from({ length: workers }, () =>
        withTenant(
          a.tenantId,
          async (tx) => {
            // Read, then write what was read plus one: two of these running at once conflict.
            const current = await tx.task.findUniqueOrThrow({ where: { tenantId_id: { tenantId: a.tenantId, id: task.id } } });
            await tx.task.update({
              where: { tenantId_id: { tenantId: a.tenantId, id: task.id } },
              data: { version: current.version + 1 },
            });
          },
          { maxAttempts: 15, onRetry: () => retries++ },
        ),
      ),
    );

    const [final] = await listTasks(a, project.id);
    expect(final.version).toBe(workers);
    expect(retries).toBeGreaterThan(0);
    console.log(`  ${workers} concurrent increments, ${retries} retried after a 40001; final version ${final.version}`);
  });

  it("treats Prisma's P2034 as retryable", async () => {
    const { isRetryable } = await import("@/lib/db");
    const err = new Prisma.PrismaClientKnownRequestError("write conflict", { code: "P2034", clientVersion: "6" });
    expect(isRetryable(err)).toBe(true);
    expect(isRetryable(new Error("something else"))).toBe(false);
  });
});
