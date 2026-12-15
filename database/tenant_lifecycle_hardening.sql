-- ============================================================================
-- Analytix tenant lifecycle hardening
-- Run this against the PLATFORM database (ryze_infinity in your screenshots).
-- Safe first pass: adds validation guards for NEW/UPDATED rows and gives you
-- reports for existing duplicates/orphan databases. It does NOT auto-delete
-- existing tenant records or databases.
-- ============================================================================

-- 1) Reject malformed tenant names on all future INSERT/UPDATE operations.
-- NOT VALID means existing bad historical rows do not block installation,
-- while PostgreSQL still enforces the constraint for new/changed rows.
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'tenants_name_format_chk'
      AND conrelid = 'public.tenants'::regclass
  ) THEN
    ALTER TABLE public.tenants
      ADD CONSTRAINT tenants_name_format_chk
      CHECK (
        char_length(btrim(name)) BETWEEN 2 AND 120
        AND name ~ '^[A-Za-z0-9]+( [A-Za-z0-9]+)*$'
        AND name ~ '[A-Za-z]'
      ) NOT VALID;
  END IF;
END $$;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'tenants_industry_chk'
      AND conrelid = 'public.tenants'::regclass
  ) THEN
    ALTER TABLE public.tenants
      ADD CONSTRAINT tenants_industry_chk
      CHECK (industry IN ('insurance','banking','healthcare','financial_services','retail','manufacturing','logistics','fmcg','education','real_estate','other')) NOT VALID;
  END IF;
END $$;

-- 2) Database-level duplicate protection that can be installed even while
-- historical duplicates still exist. Advisory locking makes concurrent creates
-- for the same normalized name serialize before the duplicate check.
CREATE OR REPLACE FUNCTION public.enforce_unique_tenant_name()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
  v_key text;
BEGIN
  v_key := lower(regexp_replace(btrim(NEW.name), '[[:space:]]+', ' ', 'g'));
  PERFORM pg_advisory_xact_lock(hashtextextended(v_key, 0));

  IF EXISTS (
    SELECT 1
    FROM public.tenants t
    WHERE t.id <> NEW.id
      AND lower(regexp_replace(btrim(t.name), '[[:space:]]+', ' ', 'g')) = v_key
  ) THEN
    RAISE EXCEPTION 'Tenant name already exists: %', NEW.name
      USING ERRCODE = '23505', CONSTRAINT = 'tenants_name_unique_ci';
  END IF;

  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_tenants_unique_name_ci ON public.tenants;
CREATE TRIGGER trg_tenants_unique_name_ci
BEFORE INSERT OR UPDATE OF name ON public.tenants
FOR EACH ROW EXECUTE FUNCTION public.enforce_unique_tenant_name();

-- 3) REPORT: existing duplicate tenant names. Clean these up through the
-- patched Admin UI so the physical database is deleted together with the row.
SELECT
  lower(regexp_replace(btrim(name), '[[:space:]]+', ' ', 'g')) AS normalized_name,
  count(*) AS duplicate_count,
  array_agg(id ORDER BY created_at) AS tenant_ids,
  array_agg(name ORDER BY created_at) AS stored_names,
  array_agg(db_name ORDER BY created_at) AS database_names
FROM public.tenants
GROUP BY 1
HAVING count(*) > 1
ORDER BY duplicate_count DESC, normalized_name;

-- 4) REPORT: malformed historical tenant names that existed before validation.
SELECT id, name, industry, db_name, created_at
FROM public.tenants
WHERE NOT (
  char_length(btrim(name)) BETWEEN 2 AND 120
  AND name ~ '^[A-Za-z0-9]+( [A-Za-z0-9]+)*$'
  AND name ~ '[A-Za-z]'
)
ORDER BY created_at;

-- 5) REPORT: tenant_* databases that exist in PostgreSQL but are not registered
-- in the platform tenants table. These are your current orphan candidates.
SELECT d.datname AS orphan_database
FROM pg_database d
WHERE d.datname LIKE 'tenant\_%' ESCAPE '\'
  AND NOT EXISTS (
    SELECT 1 FROM public.tenants t WHERE t.db_name = d.datname
  )
ORDER BY d.datname;

-- 6) Generate REVIEW-ONLY cleanup SQL for orphan databases. Copy and run ONLY
-- the rows you have verified are truly test/orphan databases.
SELECT format('DROP DATABASE %I WITH (FORCE);', d.datname) AS reviewed_drop_command
FROM pg_database d
WHERE d.datname LIKE 'tenant\_%' ESCAPE '\'
  AND NOT EXISTS (
    SELECT 1 FROM public.tenants t WHERE t.db_name = d.datname
  )
ORDER BY d.datname;

-- 7) AFTER you have removed historical duplicates, add the final unique index.
-- Run this statement separately after the duplicate report above returns 0 rows.
-- CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS uq_tenants_name_ci
--   ON public.tenants ((lower(btrim(name))));

-- 8) AFTER you have repaired/deleted historical malformed rows, optionally
-- validate the NOT VALID constraints so PostgreSQL confirms all old rows too.
-- ALTER TABLE public.tenants VALIDATE CONSTRAINT tenants_name_format_chk;
-- ALTER TABLE public.tenants VALIDATE CONSTRAINT tenants_industry_chk;
