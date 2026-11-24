// Apply db/security.sql one statement at a time, as the owner (DIRECT_DATABASE_URL).
import { readFileSync } from "node:fs";
import { PrismaClient } from "@prisma/client";

try {
  process.loadEnvFile(".env");
} catch {
  // the environment already has the variables
}
const url = process.env.DIRECT_DATABASE_URL;
if (!url) throw new Error("DIRECT_DATABASE_URL is not set");

// Split on semicolons at the end of a line, except inside a $$-quoted function body.
function statements(sql) {
  const out = [];
  let current = "";
  let inBody = false;
  for (const line of sql.split("\n")) {
    if (!inBody && line.trimStart().startsWith("--")) continue;
    current += line + "\n";
    if ((line.match(/\$\$/g) ?? []).length % 2 === 1) inBody = !inBody;
    if (!inBody && line.trimEnd().endsWith(";")) {
      out.push(current.trim().replace(/;$/, ""));
      current = "";
    }
  }
  if (current.trim()) out.push(current.trim());
  return out;
}

const prisma = new PrismaClient({ datasourceUrl: url });
try {
  const all = statements(readFileSync(new URL("../db/security.sql", import.meta.url), "utf8"));
  for (const statement of all) await prisma.$executeRawUnsafe(statement);
  console.log(`db/security.sql: ${all.length} statements applied`);
} finally {
  await prisma.$disconnect();
}
