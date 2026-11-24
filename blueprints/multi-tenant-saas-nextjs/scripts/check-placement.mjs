// Report, for each region, whether the cluster can lose that region and keep serving the app:
// every range the app needs must keep a majority of its voting replicas outside it. Checks every
// range in the cluster (the app's tables and the system ranges), as the owner (DIRECT_DATABASE_URL).
//
//   node scripts/check-placement.mjs          report once; exit 1 if some region can't be lost
//   node scripts/check-placement.mjs --wait   repeat until every region can be lost (up to 10 minutes)
//
// After a change of survival goal, replicas move in the background: wait for this before you test a failure.
// A range counts only once it has settled: as many voters as its table's zone configuration asks for, and no
// learner replicas. Until then its replicas are still moving, so where they are now says nothing: right after
// SURVIVE REGION FAILURE, a range with the 3 voters of the old survival goal can look as if it could lose any
// region, and then pass through 4 voters, 2 of them in the primary region, on its way to 5.
import { PrismaClient } from "@prisma/client";

try {
  process.loadEnvFile(".env");
} catch {
  // the environment already has the variables
}
const url = process.env.DIRECT_DATABASE_URL;
if (!url) throw new Error("DIRECT_DATABASE_URL is not set");
const wait = process.argv.includes("--wait");

const regionOf = (locality) => /region=([^,]+)/.exec(locality)?.[1] ?? "unknown";
const ident = (name) => '"' + name.replaceAll('"', '""') + '"';

// The number of voters each of the app's tables should have, from its zone configuration.
async function targetVoters(prisma, db) {
  const tables = await prisma.$queryRawUnsafe(
    `SELECT DISTINCT table_name AS tbl FROM [SHOW CLUSTER RANGES WITH TABLES] WHERE database_name = $1`,
    db,
  );
  const targets = new Map();
  for (const { tbl } of tables) {
    const [zone] = await prisma.$queryRawUnsafe(`SHOW ZONE CONFIGURATION FROM TABLE ${ident(db)}.public.${ident(tbl)}`);
    const n = /num_voters = (\d+)/.exec(zone.raw_config_sql) ?? /num_replicas = (\d+)/.exec(zone.raw_config_sql);
    if (n) targets.set(tbl, Number(n[1]));
  }
  return targets;
}

async function check(prisma) {
  const [{ db }] = await prisma.$queryRaw`SELECT current_database() AS db`;
  const regions = (await prisma.$queryRawUnsafe("SELECT region FROM [SHOW REGIONS FROM CLUSTER]")).map((r) => r.region);
  const targets = await targetVoters(prisma, db);
  const ranges = await prisma.$queryRawUnsafe(
    `SELECT range_id::INT AS id, coalesce(database_name, '') AS db, coalesce(table_name, '') AS tbl,
            voting_replicas AS voters, learner_replicas AS learners, replicas, replica_localities AS localities
       FROM [SHOW CLUSTER RANGES WITH TABLES, DETAILS]`,
  );
  const blockers = Object.fromEntries(regions.map((r) => [r, new Set()]));
  const moving = new Set();
  for (const range of ranges) {
    const voters = range.voters.map((v) => Number(v));
    const name = range.tbl ? `${range.db}.${range.tbl}` : `range ${range.id}`;
    if (range.learners.length > 0 || (range.db === db && voters.length < (targets.get(range.tbl) ?? 0))) moving.add(name);
    const perRegion = {};
    range.replicas.forEach((store, i) => {
      if (voters.includes(Number(store))) perRegion[regionOf(range.localities[i])] = (perRegion[regionOf(range.localities[i])] ?? 0) + 1;
    });
    const majority = Math.floor(voters.length / 2) + 1;
    for (const region of regions) {
      if (voters.length - (perRegion[region] ?? 0) < majority) blockers[region].add(name);
    }
  }
  return { regions, blockers, moving, total: ranges.length };
}

const prisma = new PrismaClient({ datasourceUrl: url });
try {
  const deadline = Date.now() + 10 * 60_000;
  for (;;) {
    const { regions, blockers, moving, total } = await check(prisma);
    const ok = moving.size === 0 && regions.every((r) => blockers[r].size === 0);
    if (ok || !wait || Date.now() > deadline) {
      console.log(`${total} ranges checked`);
      if (moving.size) console.log(`still moving to their zone configuration: ${moving.size} ranges, e.g. ${[...moving].slice(0, 4).join(", ")}`);
      for (const region of regions) {
        const b = [...blockers[region]];
        console.log(b.length ? `${region}: can't be lost yet: ${b.length} ranges, e.g. ${b.slice(0, 4).join(", ")}` : `${region}: can be lost`);
      }
      process.exitCode = ok ? 0 : 1;
      break;
    }
    await new Promise((resolve) => setTimeout(resolve, 5000));
  }
} finally {
  await prisma.$disconnect();
}
