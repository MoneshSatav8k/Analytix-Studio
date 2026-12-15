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


-- Application account permissions. Safe to run repeatedly.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ryze_app') THEN
        GRANT USAGE ON SCHEMA public TO ryze_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON metadata_sources, metadata_tables, metadata_columns, metadata_relationships TO ryze_app;
        GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO ryze_app;
    END IF;
END $$;
