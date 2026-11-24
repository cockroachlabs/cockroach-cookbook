-- Tenant isolation for multi-tenant-saas-nextjs. Applied after the Prisma migrations by
-- scripts/apply-security.mjs (npm run db:migrate runs both). Every statement is
-- idempotent, so it is safe to run on every deploy.
--
-- Why this isn't a Prisma migration: on CockroachDB v26.1, prisma migrate deploy
-- fails on ALTER TABLE ... ROW LEVEL SECURITY and CREATE POLICY with "only
-- implemented in the declarative schema changer". The same statements succeed when
-- sent one at a time, which is what the apply script does.

-- The tenant for the current transaction. The app sets it with
--   SELECT set_config('application_name', 'tenant:<uuid>', true)
-- as the first statement of every transaction. Anything else yields NULL, which no row matches.
CREATE OR REPLACE FUNCTION current_tenant_id() RETURNS UUID LANGUAGE SQL STABLE AS $$
  SELECT CASE WHEN current_setting('application_name', true) ~ '^tenant:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
              THEN substr(current_setting('application_name', true), 8)::UUID END
$$;

-- The role the application connects as. It owns nothing, so row-level security always applies to it.
CREATE ROLE IF NOT EXISTS saas_app WITH LOGIN;
GRANT SELECT, INSERT ON tenants, users, api_keys TO saas_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON memberships, projects, tasks TO saas_app;
GRANT EXECUTE ON FUNCTION current_tenant_id() TO saas_app;

-- Every tenant-owned table shows and accepts only the current tenant's rows.
-- FORCE applies the policies to the table owner as well.
ALTER TABLE memberships ENABLE ROW LEVEL SECURITY, FORCE ROW LEVEL SECURITY;
ALTER TABLE projects ENABLE ROW LEVEL SECURITY, FORCE ROW LEVEL SECURITY;
ALTER TABLE tasks ENABLE ROW LEVEL SECURITY, FORCE ROW LEVEL SECURITY;

CREATE POLICY IF NOT EXISTS tenant_isolation ON memberships AS PERMISSIVE FOR ALL TO PUBLIC
  USING (tenant_id = current_tenant_id()) WITH CHECK (tenant_id = current_tenant_id());
CREATE POLICY IF NOT EXISTS tenant_isolation ON projects AS PERMISSIVE FOR ALL TO PUBLIC
  USING (tenant_id = current_tenant_id()) WITH CHECK (tenant_id = current_tenant_id());
CREATE POLICY IF NOT EXISTS tenant_isolation ON tasks AS PERMISSIVE FOR ALL TO PUBLIC
  USING (tenant_id = current_tenant_id()) WITH CHECK (tenant_id = current_tenant_id());
