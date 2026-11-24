-- Table localities for the multi-region stage. Applied by scripts/apply-multi-region.mjs
-- (npm run db:multi-region) after it has given the database its regions and survival goal.
-- Every statement is idempotent. Nothing in the app or the Prisma schema changes.

-- Read on almost every request (sign-in, foreign key checks) and written only at sign-up:
-- a copy in every region, so reads are local everywhere. Writes to them are slower.
ALTER TABLE tenants SET LOCALITY GLOBAL;
ALTER TABLE users SET LOCALITY GLOBAL;
ALTER TABLE memberships SET LOCALITY GLOBAL;
ALTER TABLE api_keys SET LOCALITY GLOBAL;

-- Written on most requests: one home, the primary region. This is the default for a table
-- in a multi-region database; it is stated here so the choice is visible.
ALTER TABLE projects SET LOCALITY REGIONAL BY TABLE IN PRIMARY REGION;
ALTER TABLE tasks SET LOCALITY REGIONAL BY TABLE IN PRIMARY REGION;
