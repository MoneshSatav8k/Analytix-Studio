-- ============================================================================
-- RYZE INFINITY — TENANT DATABASE TEMPLATE
-- ============================================================================
-- Run this ONCE for every new company, against a brand new, separate
-- database you create just for them (e.g. "tenant_vantage_insurance").
-- Then add ONE row to the Platform database's `tenants` table pointing
-- at it (db_name = the database name you used here).
--
-- Notice there is NO "tenant_id" column anywhere in this file. That's
-- on purpose — this whole database belongs to exactly one company, so
-- there's nothing to filter by. This is what makes every table simpler
-- than before: no extra column to remember, no risk of ever forgetting
-- a WHERE tenant_id = ... check, because there's nothing to check
-- against — the separate database itself IS the wall between companies.
--
-- Only a FEW tables get privacy rules (Row-Level Security), and only
-- for things that need to stay private to ONE PERSON even within the
-- same company (their saved credentials, their own chat history, their
-- personal Genie settings, their dashboard). Everything else in a
-- company's data — its use cases, its business glossary, its shared
-- Databricks connection, its audit log — is visible to everyone in that
-- company who has the right permission, the same simple way a shared
-- office filing cabinet works.
-- ============================================================================

CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- Reads Postgres session variable app.current_user_id, safely — an
-- empty string (which happens when the variable was never set) would
-- normally crash a UUID comparison; NULLIF turns that into a clean
-- NULL instead, so a policy check just correctly matches nothing rather
-- than erroring.
CREATE OR REPLACE FUNCTION current_user_id_safe() RETURNS UUID AS $$
    SELECT NULLIF(current_setting('app.current_user_id', true), '')::UUID;
$$ LANGUAGE sql STABLE;


-- ============================================================================
-- People, roles, permissions
-- ============================================================================

CREATE TABLE users (
    id                     UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    email                  TEXT NOT NULL UNIQUE,
    display_name           TEXT NOT NULL,
    password_hash          TEXT,
    auth_provider          TEXT NOT NULL DEFAULT 'local',   -- 'local' | 'google' | 'microsoft' | 'github'
    oauth_subject          TEXT,
    is_active              BOOLEAN NOT NULL DEFAULT true,
    failed_login_attempts  INT NOT NULL DEFAULT 0,
    locked_until           TIMESTAMPTZ,
    created_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_login_at          TIMESTAMPTZ
);

CREATE TABLE roles (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    role_key    TEXT UNIQUE,                  -- non-null only for Analytix built-in domain roles
    name        TEXT NOT NULL UNIQUE,
    description TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Same fixed list of permission codes in every tenant database — copy
-- this exact INSERT into every new tenant so the meaning of each code
-- never drifts between companies.
CREATE TABLE permissions (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    code        TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL
);

INSERT INTO permissions (code, description) VALUES
    ('data:query',         'Use Ask AI and run governed analytical queries'),
    ('genie:access',       'Use the Genie analytical workspace'),
    ('usecase:access',     'View and run approved Use Cases'),
    ('usecase:manage',     'Create, edit, preview and delete Use Cases'),
    ('dashboard:manage',   'View and manage analytical dashboards'),
    ('audit:view',         'View tenant governance activity and review context'),
    ('governance:manage',  'Approve, reject or hold governed HITL requests'),
    ('tenant:manage',      'Legacy tenant-management compatibility permission'),
    ('tenant:admin',       'Protected Tenant Admin capability'),
    ('data_access:manage', 'Manage tenant data-access grants, overrides and enforcement'),
    ('semantic:manage',    'Manage the tenant semantic/business layer'),
    ('schema:read_all',    'Administrative visibility across all onboarded tenant schemas and tables');

CREATE TABLE role_permissions (
    role_id       UUID NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    permission_id UUID NOT NULL REFERENCES permissions(id) ON DELETE CASCADE,
    PRIMARY KEY (role_id, permission_id)
);

CREATE TABLE user_roles (
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role_id UUID NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    PRIMARY KEY (user_id, role_id)
);

-- Built-in roles are seeded immediately after this template by
-- services/role_catalog.py using the tenant's industry. Every tenant gets a
-- protected Tenant Admin role plus domain-specific business/analytics roles.
-- The template intentionally does NOT create a universal Team Member role.

CREATE TABLE user_feature_overrides (
    user_id          UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    permission_code  TEXT NOT NULL,
    enabled          BOOLEAN NOT NULL DEFAULT true,
    updated_by       TEXT,
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, permission_code)
);

CREATE TABLE rbac_catalog_state (
    id          SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id=1),
    version     INT NOT NULL,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);


-- ============================================================================
-- Business content — visible tenant-wide (to anyone with the right
-- permission), simple, no per-row privacy rules needed
-- ============================================================================

CREATE TABLE use_cases (
    id                UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    title             TEXT NOT NULL,
    description       TEXT,
    category          TEXT,
    sample_question   TEXT NOT NULL,
    icon_key          TEXT,
    generated_sql     TEXT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE schema_annotations (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    table_name  TEXT NOT NULL,
    column_name TEXT,
    note        TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE governance_reviews (
    id             UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id        UUID REFERENCES users(id) ON DELETE SET NULL,
    question       TEXT NOT NULL,
    check_type     TEXT NOT NULL,
    reason         TEXT,
    status         TEXT NOT NULL DEFAULT 'pending',  -- pending | approved | rejected | hold
    reviewed_by    UUID REFERENCES users(id) ON DELETE SET NULL,
    reviewed_at    TIMESTAMPTZ,
    decision_note  TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE audit_log (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id     UUID REFERENCES users(id) ON DELETE SET NULL,
    action      TEXT NOT NULL,
    details     JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- This company's shared Databricks (or other) connection — "Query
-- Parameters," managed by the Platform Super Admin for this one tenant.
CREATE TABLE data_source_connections (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    platform    TEXT NOT NULL,             -- 'databricks' | 'local_demo'
    config      JSONB NOT NULL DEFAULT '{}'::jsonb,   -- host, warehouse_id, catalog, schema
    secret_ref  TEXT,                       -- POINTER to the real secret, never the secret itself
    is_active   BOOLEAN NOT NULL DEFAULT true,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);


-- ============================================================================
-- Genie settings — tenant-wide default, OR one person's personal
-- override (user_id NULL = default for everyone; a real user_id = just
-- for them). Not secret, just personal preference, so this is visible
-- tenant-wide too — no RLS needed, simple to read.
-- ============================================================================

CREATE TABLE genie_query_parameter_fields (
    id            UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id       UUID REFERENCES users(id) ON DELETE CASCADE,  -- NULL = default for everyone
    field_name    TEXT NOT NULL,
    options       TEXT[] NOT NULL,
    display_order INT NOT NULL DEFAULT 0
);

CREATE TABLE genie_question_templates (
    id        UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id   UUID REFERENCES users(id) ON DELETE CASCADE,     -- NULL = default for everyone
    template  TEXT NOT NULL
);
CREATE UNIQUE INDEX genie_question_templates_scope_idx
    ON genie_question_templates (COALESCE(user_id, '00000000-0000-0000-0000-000000000000'));

CREATE TABLE genie_suggested_questions (
    id            UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id       UUID REFERENCES users(id) ON DELETE CASCADE,  -- NULL = default for everyone
    question_text TEXT NOT NULL,
    display_order INT NOT NULL DEFAULT 0
);


-- ============================================================================
-- RYZE INFINITY — TENANT-LOCAL SEMANTIC METADATA REGISTRY
-- Run this against every existing tenant database.
-- New tenant databases must receive the same objects from
-- 02_tenant_database_template.sql.
--
-- IMPORTANT: No table below belongs in the platform database. The physical
-- Databricks schema, pseudo identifiers, semantic names, relationships and
-- metadata versions are tenant-local.
-- ============================================================================

CREATE TABLE IF NOT EXISTS metadata_sources (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    source_key TEXT NOT NULL, -- shared OR user:<uuid>
    platform TEXT NOT NULL DEFAULT 'databricks',
    catalog_name TEXT NOT NULL,
    schema_name TEXT NOT NULL,
    metadata_version INT NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'pending', -- pending|discovering|ready|failed
    enrichment_mode TEXT NOT NULL DEFAULT 'deterministic', -- deterministic|llm
    last_scanned_at TIMESTAMPTZ,
    last_error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (source_key, catalog_name, schema_name)
);

CREATE TABLE IF NOT EXISTS metadata_tables (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    source_id UUID NOT NULL REFERENCES metadata_sources(id) ON DELETE CASCADE,
    physical_name TEXT NOT NULL,
    pseudo_name TEXT NOT NULL UNIQUE,
    semantic_name TEXT NOT NULL,
    description TEXT,
    confidence NUMERIC(5,4),
    approved BOOLEAN NOT NULL DEFAULT false,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (source_id, physical_name)
);

CREATE TABLE IF NOT EXISTS metadata_columns (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    source_id UUID NOT NULL REFERENCES metadata_sources(id) ON DELETE CASCADE,
    table_id UUID NOT NULL REFERENCES metadata_tables(id) ON DELETE CASCADE,
    physical_name TEXT NOT NULL,
    pseudo_name TEXT NOT NULL UNIQUE,
    semantic_name TEXT NOT NULL,
    description TEXT,
    data_type TEXT NOT NULL,
    semantic_type TEXT,
    synonyms JSONB NOT NULL DEFAULT '[]'::jsonb,
    sensitivity_level TEXT NOT NULL DEFAULT 'internal',
    confidence NUMERIC(5,4),
    is_filterable BOOLEAN NOT NULL DEFAULT true,
    is_groupable BOOLEAN NOT NULL DEFAULT true,
    is_aggregatable BOOLEAN NOT NULL DEFAULT false,
    approved BOOLEAN NOT NULL DEFAULT false,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (table_id, physical_name)
);

CREATE TABLE IF NOT EXISTS metadata_relationships (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    source_id UUID NOT NULL REFERENCES metadata_sources(id) ON DELETE CASCADE,
    from_table_id UUID NOT NULL REFERENCES metadata_tables(id) ON DELETE CASCADE,
    from_column_id UUID NOT NULL REFERENCES metadata_columns(id) ON DELETE CASCADE,
    to_table_id UUID NOT NULL REFERENCES metadata_tables(id) ON DELETE CASCADE,
    to_column_id UUID NOT NULL REFERENCES metadata_columns(id) ON DELETE CASCADE,
    relationship_type TEXT NOT NULL DEFAULT 'foreign_key',
    confidence NUMERIC(5,4),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (source_id, from_column_id, to_column_id)
);

CREATE INDEX IF NOT EXISTS idx_metadata_sources_status
    ON metadata_sources(status);
CREATE INDEX IF NOT EXISTS idx_metadata_tables_source
    ON metadata_tables(source_id);
CREATE INDEX IF NOT EXISTS idx_metadata_columns_source
    ON metadata_columns(source_id);
CREATE INDEX IF NOT EXISTS idx_metadata_columns_semantic
    ON metadata_columns(source_id, semantic_name);
CREATE INDEX IF NOT EXISTS idx_metadata_relationships_source
    ON metadata_relationships(source_id);

-- A tenant DB is already physically isolated, but these tables still use
-- RLS so the same deployment can safely use the tenant role and older
-- mixed-mode environments without widening access.
ALTER TABLE metadata_sources ENABLE ROW LEVEL SECURITY;
ALTER TABLE metadata_tables ENABLE ROW LEVEL SECURITY;
ALTER TABLE metadata_columns ENABLE ROW LEVEL SECURITY;
ALTER TABLE metadata_relationships ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS metadata_sources_tenant_access ON metadata_sources;
CREATE POLICY metadata_sources_tenant_access ON metadata_sources
    FOR ALL USING (true) WITH CHECK (true);
DROP POLICY IF EXISTS metadata_tables_tenant_access ON metadata_tables;
CREATE POLICY metadata_tables_tenant_access ON metadata_tables
    FOR ALL USING (true) WITH CHECK (true);
DROP POLICY IF EXISTS metadata_columns_tenant_access ON metadata_columns;
CREATE POLICY metadata_columns_tenant_access ON metadata_columns
    FOR ALL USING (true) WITH CHECK (true);
DROP POLICY IF EXISTS metadata_relationships_tenant_access ON metadata_relationships;
CREATE POLICY metadata_relationships_tenant_access ON metadata_relationships
    FOR ALL USING (true) WITH CHECK (true);


-- ============================================================================
-- PRIVATE tables — only these get Row-Level Security, because these are
-- the only things that need to stay private to ONE person within a
-- company that otherwise shares everything openly.
-- ============================================================================

-- Each person's own personal Databricks/LLM credentials.
CREATE TABLE user_credentials (
    id                          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id                     UUID NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    databricks_host             TEXT,
    databricks_warehouse_id     TEXT,
    databricks_catalog          TEXT,
    databricks_schema           TEXT,
    databricks_pat_secret_ref   TEXT,
    databricks_genie_space_id   TEXT,
    llm_mode                    TEXT NOT NULL DEFAULT 'platform' CHECK (llm_mode IN ('platform','user_only','user_with_fallback')),
    llm_provider                TEXT,
    llm_api_key_secret_ref      TEXT,
    last_validated_at           TIMESTAMPTZ,
    last_validation_ok          BOOLEAN,
    created_at                  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at                  TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE user_credentials ENABLE ROW LEVEL SECURITY;
CREATE POLICY user_owns_credentials ON user_credentials
    USING (user_id = current_user_id_safe());

-- The actual encrypted secret values user_credentials' *_secret_ref
-- columns point at.
CREATE TABLE local_secrets (
    secret_ref      TEXT PRIMARY KEY,
    encrypted_value TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Each person's own Ask AI conversation history.
CREATE TABLE chat_conversations (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id     UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title       TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE chat_conversations ENABLE ROW LEVEL SECURITY;
CREATE POLICY user_owns_conversations ON chat_conversations
    USING (user_id = current_user_id_safe());

CREATE TABLE chat_messages (
    id               UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    conversation_id  UUID NOT NULL REFERENCES chat_conversations(id) ON DELETE CASCADE,
    role             TEXT NOT NULL,       -- 'user' | 'assistant'
    content          TEXT NOT NULL,
    chart_data       JSONB,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE chat_messages ENABLE ROW LEVEL SECURITY;
CREATE POLICY user_owns_messages ON chat_messages
    USING (conversation_id IN (SELECT id FROM chat_conversations WHERE user_id = current_user_id_safe()));

-- Who has shared their whole dashboard with whom — by email, only
-- between two people who both already have a login in this same
-- company (the lookup for this happens in the tenant's own users
-- table, so it can never reach across into another company at all).
-- Defined BEFORE pinned_items since pinned_items' own sharing policy
-- (below) needs to reference this table.
CREATE TABLE dashboard_shares (
    id                    UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    owner_user_id         UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    shared_with_user_id   UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (owner_user_id, shared_with_user_id)
);
ALTER TABLE dashboard_shares ENABLE ROW LEVEL SECURITY;
CREATE POLICY dashboard_shares_owner_full ON dashboard_shares
    FOR ALL USING (owner_user_id = current_user_id_safe());
CREATE POLICY dashboard_shares_recipient_read ON dashboard_shares
    FOR SELECT USING (shared_with_user_id = current_user_id_safe());

-- Dashboard pins — private to whoever pinned them, unless that person
-- has shared their WHOLE dashboard with you (dashboard_shares, above).
CREATE TABLE pinned_items (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id     UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    source      TEXT NOT NULL,          -- 'ask_ai' | 'genie' | 'use_case'
    item_type   TEXT NOT NULL,          -- 'insight' | 'table' | 'chart'
    title       TEXT NOT NULL,
    payload     JSONB NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE pinned_items ENABLE ROW LEVEL SECURITY;
CREATE POLICY pinned_items_owner_full ON pinned_items
    FOR ALL USING (user_id = current_user_id_safe());
CREATE POLICY pinned_items_shared_read ON pinned_items
    FOR SELECT USING (EXISTS (
        SELECT 1 FROM dashboard_shares ds
        WHERE ds.owner_user_id = pinned_items.user_id
          AND ds.shared_with_user_id = current_user_id_safe()
    ));
