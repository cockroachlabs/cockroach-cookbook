import { afterAll, describe, expect, it } from "vitest";
import { PrismaClient } from "@prisma/client";

// Checks the multi-region stage (npm run db:multi-region). On a database with no regions,
// such as a local single node, the suite is skipped; the other suites run either way.
const owner = new PrismaClient({ datasourceUrl: process.env.DIRECT_DATABASE_URL });
afterAll(() => owner.$disconnect());

const [db] = await owner.$queryRawUnsafe<{ primary_region: string | null; regions: string[]; survival_goal: string | null }[]>(
  "SELECT primary_region, regions, survival_goal FROM [SHOW DATABASES] WHERE database_name = current_database()",
);
const multiRegion = db.regions.length > 1;

describe.skipIf(!multiRegion)("the multi-region stage", () => {
  it("has its primary region, every region named, and the survival goal", () => {
    expect(db.regions).toContain(process.env.DB_PRIMARY_REGION ?? db.primary_region);
    for (const region of (process.env.DB_REGIONS ?? "").split(",").filter(Boolean)) expect(db.regions).toContain(region);
    expect(db.survival_goal).toBe(process.env.DB_SURVIVE ?? "region");
  });

  it("gives each table the locality in db/multi-region.sql", async () => {
    const rows = await owner.$queryRawUnsafe<{ table_name: string; locality: string }[]>(
      "SELECT table_name, locality FROM [SHOW TABLES] WHERE schema_name = 'public' ORDER BY table_name",
    );
    expect(Object.fromEntries(rows.map((r) => [r.table_name, r.locality]))).toEqual({
      _prisma_migrations: "REGIONAL BY TABLE IN PRIMARY REGION",
      api_keys: "GLOBAL",
      memberships: "GLOBAL",
      projects: "REGIONAL BY TABLE IN PRIMARY REGION",
      tasks: "REGIONAL BY TABLE IN PRIMARY REGION",
      tenants: "GLOBAL",
      users: "GLOBAL",
    });
  });

  it("keeps row-level security on every tenant-owned table", async () => {
    const rows = await owner.$queryRawUnsafe<{ relname: string }[]>(
      `SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
       WHERE n.nspname = 'public' AND c.relrowsecurity AND c.relforcerowsecurity ORDER BY c.relname`,
    );
    expect(rows.map((r) => r.relname)).toEqual(["memberships", "projects", "tasks"]);
  });
});
