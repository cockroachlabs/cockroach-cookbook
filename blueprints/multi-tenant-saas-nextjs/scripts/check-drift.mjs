// Fail if prisma/schema.prisma and the migrations disagree (needs SHADOW_DATABASE_URL).
import { execFileSync } from "node:child_process";

try {
  process.loadEnvFile(".env");
} catch {
  // the environment already has the variables
}
const shadow = process.env.SHADOW_DATABASE_URL;
if (!shadow) throw new Error("SHADOW_DATABASE_URL is not set");

execFileSync(
  "npx",
  ["prisma", "migrate", "diff", "--from-migrations", "prisma/migrations", "--to-schema-datamodel", "prisma/schema.prisma",
    "--shadow-database-url", shadow, "--exit-code"],
  { stdio: "inherit" },
);
console.log("schema.prisma matches the migrations");
