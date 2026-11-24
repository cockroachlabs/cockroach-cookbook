# Working in this repo (for coding agents)

Each project is a directory under `blueprints/`, `recipes/` or `migrations/`, with its own dependencies and
its own `AGENTS.md`. Read that project's `AGENTS.md` before changing it, and run commands from inside its directory.

- Change one project at a time; don't share code between projects.
- A new project needs: a README (what it builds, how to run it locally and on CockroachDB Basic,
  what it costs, how it grows without switching databases), an `AGENTS.md`, tests that run against a real
  CockroachDB node, and an entry in `.github/workflows/ci.yml` and in the root README's tables.
- Never run destructive commands (`prisma migrate reset`, `DROP DATABASE`) against a database you
  didn't create for the task.
