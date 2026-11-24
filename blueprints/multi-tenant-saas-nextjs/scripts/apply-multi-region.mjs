// Make the app's database multi-region, then apply db/multi-region.sql, as the owner
// (DIRECT_DATABASE_URL). The cluster must already have nodes in every region you name:
//
//   DB_PRIMARY_REGION=us-east1 DB_REGIONS=us-west1,europe-west1 npm run db:multi-region
//
// DB_SURVIVE is "region" (the default; needs 3 or more regions) or "zone".
// Every statement is idempotent, so it is safe to run again.
import { readFileSync } from "node:fs";
import { PrismaClient } from "@prisma/client";

try {
  process.loadEnvFile(".env");
} catch {
  // the environment already has the variables
}
const url = process.env.DIRECT_DATABASE_URL;
if (!url) throw new Error("DIRECT_DATABASE_URL is not set");
const primary = process.env.DB_PRIMARY_REGION;
const others = (process.env.DB_REGIONS ?? "").split(",").map((r) => r.trim()).filter(Boolean);
const survive = (process.env.DB_SURVIVE ?? "region").toLowerCase();
if (!primary) throw new Error("DB_PRIMARY_REGION is not set (SHOW REGIONS FROM CLUSTER lists the names)");
if (!["region", "zone"].includes(survive)) throw new Error('DB_SURVIVE must be "region" or "zone"');
if (survive === "region" && others.length < 2) throw new Error("surviving a region failure needs 3 or more regions");

const ident = (name) => '"' + name.replaceAll('"', '""') + '"';

const prisma = new PrismaClient({ datasourceUrl: url });
try {
  const [{ db }] = await prisma.$queryRaw`SELECT current_database() AS db`;
  const cluster = (await prisma.$queryRawUnsafe("SELECT region FROM [SHOW REGIONS FROM CLUSTER]")).map((r) => r.region);
  for (const region of [primary, ...others]) {
    if (!cluster.includes(region)) throw new Error(`the cluster has no region ${region}; it has: ${cluster.join(", ")}`);
  }

  const statements = [
    `ALTER DATABASE ${ident(db)} SET PRIMARY REGION ${ident(primary)}`,
    ...others.map((r) => `ALTER DATABASE ${ident(db)} ADD REGION IF NOT EXISTS ${ident(r)}`),
    `ALTER DATABASE ${ident(db)} SURVIVE ${survive.toUpperCase()} FAILURE`,
    ...readFileSync(new URL("../db/multi-region.sql", import.meta.url), "utf8")
      .split("\n")
      .filter((line) => !line.trimStart().startsWith("--"))
      .join("\n")
      .split(/;\s*\n/)
      .map((s) => s.trim().replace(/;$/, ""))
      .filter(Boolean),
  ];
  for (const statement of statements) await prisma.$executeRawUnsafe(statement);
  console.log(`${db}: primary region ${primary}, regions ${[primary, ...others].join(", ")}, survives ${survive} failure`);
  console.log(`db/multi-region.sql applied (${statements.length} statements)`);

  // Every query on a table with row-level security reads the system table that records which
  // roles bypass RLS. Keep the system database's leaseholders in the primary region, as the
  // multi-region docs recommend, so that read stays local there.
  try {
    await prisma.$executeRawUnsafe(
      `ALTER DATABASE system CONFIGURE ZONE USING lease_preferences = '[[+region=${primary.replaceAll("'", "''")}]]'`,
    );
    console.log(`system database: leaseholders preferred in ${primary}`);
  } catch (err) {
    console.warn(`system database: lease preference not set (${err.message.split("\n")[0]})`);
  }
} finally {
  await prisma.$disconnect();
}
