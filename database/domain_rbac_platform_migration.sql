-- Analytix domain-RBAC platform migration
-- Run once on PLATFORM_DATABASE_URL (normally ryze_infinity), not on tenant DBs.
-- The actual role catalog lives inside each tenant DB and is migrated by
-- backend/scripts/migrate_domain_rbac.py.

BEGIN;

-- Expand the supported industry catalog used by domain role templates.
ALTER TABLE public.tenants
    DROP CONSTRAINT IF EXISTS tenants_industry_chk;

ALTER TABLE public.tenants
    ADD CONSTRAINT tenants_industry_chk
    CHECK (industry IN (
        'insurance', 'banking', 'healthcare', 'financial_services', 'retail',
        'manufacturing', 'logistics', 'fmcg', 'education', 'real_estate', 'other'
    )) NOT VALID;

-- Existing values must already be one of the allowed values before this
-- succeeds. If it fails, inspect the invalid rows rather than deleting data.
ALTER TABLE public.tenants VALIDATE CONSTRAINT tenants_industry_chk;

COMMIT;
