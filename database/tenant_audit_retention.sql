-- ANALYTIX: tenant audit retention for hard-delete lifecycle
-- Run once on the PLATFORM database (ryze_infinity), not on any tenant_* DB.
--
-- Purpose:
--   * The tenant's physical database may be dropped when Super Admin deletes a tenant.
--   * Full audit history must survive that deletion.
--   * This archive deliberately has NO foreign key back to tenants, so tenant deletion
--     cannot cascade into retained audit data.

CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

CREATE TABLE IF NOT EXISTS public.tenant_audit_archive (
    id                         UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    archive_source             TEXT NOT NULL,
    original_audit_id          UUID,
    tenant_id                  UUID NOT NULL,
    tenant_name_snapshot       TEXT NOT NULL,
    tenant_db_name_snapshot    TEXT,
    user_id                    UUID,
    user_email_snapshot        TEXT,
    user_display_name_snapshot TEXT,
    action                     TEXT NOT NULL,
    details                    JSONB NOT NULL DEFAULT '{}'::jsonb,
    event_created_at           TIMESTAMPTZ NOT NULL,
    archived_at                TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT tenant_audit_archive_source_chk
      CHECK (archive_source IN ('tenant_audit', 'platform_index', 'tenant_lifecycle')),

    -- NULL original IDs are allowed for lifecycle events. For source records this
    -- makes retrying a partially completed deletion idempotent.
    CONSTRAINT tenant_audit_archive_source_event_uk
      UNIQUE (archive_source, original_audit_id)
);

CREATE INDEX IF NOT EXISTS idx_tenant_audit_archive_tenant
    ON public.tenant_audit_archive(tenant_id, event_created_at DESC);

CREATE INDEX IF NOT EXISTS idx_tenant_audit_archive_user
    ON public.tenant_audit_archive(user_id, event_created_at DESC);

CREATE INDEX IF NOT EXISTS idx_tenant_audit_archive_action
    ON public.tenant_audit_archive(action, event_created_at DESC);

CREATE INDEX IF NOT EXISTS idx_tenant_audit_archive_time
    ON public.tenant_audit_archive(event_created_at DESC);

COMMENT ON TABLE public.tenant_audit_archive IS
'Immutable cross-tenant audit archive retained after hard tenant deletion. Contains snapshots only; no FK to tenants by design.';

-- Verification
SELECT
    table_schema,
    table_name
FROM information_schema.tables
WHERE table_schema='public'
  AND table_name='tenant_audit_archive';
