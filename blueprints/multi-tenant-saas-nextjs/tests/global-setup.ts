import { execSync } from "node:child_process";

// Apply any pending migrations before the suite runs. Nothing is dropped: every test
// creates its own tenants, so the suite can share a database with your dev data.
export default function setup() {
  try {
    process.loadEnvFile(".env");
  } catch {
    // CI sets the variables directly
  }
  for (const name of ["DATABASE_URL", "DIRECT_DATABASE_URL"]) {
    if (!process.env[name]) throw new Error(`${name} is not set: copy .env.example to .env`);
  }
  execSync("npm run db:migrate", { stdio: "inherit" });
}
