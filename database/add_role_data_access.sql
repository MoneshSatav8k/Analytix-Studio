-- Analytix Studio - Phase 7A
-- Run in tenant databases only. Do NOT run in ryze_infinity.

BEGIN;

CREATE TABLE IF NOT EXISTS data_access_settings (
    id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    enforcement_mode TEXT NOT NULL DEFAULT 'permissive'
        CHECK (enforcement_mode IN ('permissive','strict')),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO data_access_settings (id, enforcement_mode)
VALUES (1, 'permissive')
ON CONFLICT (id) DO NOTHING;

CREATE TABLE IF NOT EXISTS role_data_access (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    role_id UUID NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    resource_type TEXT NOT NULL CHECK (
        resource_type IN ('all','source','table','column','metric','dimension')
    ),
    source_id UUID REFERENCES metadata_sources(id) ON DELETE CASCADE,
    table_id UUID REFERENCES metadata_tables(id) ON DELETE CASCADE,
    column_id UUID REFERENCES metadata_columns(id) ON DELETE CASCADE,
    metric_id UUID REFERENCES semantic_metrics(id) ON DELETE CASCADE,
    dimension_id UUID REFERENCES semantic_dimensions(id) ON DELETE CASCADE,
    can_query BOOLEAN NOT NULL DEFAULT true,
    can_view_detail BOOLEAN NOT NULL DEFAULT false,
    can_export BOOLEAN NOT NULL DEFAULT false,
    row_filter_json JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (
        (resource_type='all' AND source_id IS NULL AND table_id IS NULL AND column_id IS NULL AND metric_id IS NULL AND dimension_id IS NULL)
        OR (resource_type='source' AND source_id IS NOT NULL AND table_id IS NULL AND column_id IS NULL AND metric_id IS NULL AND dimension_id IS NULL)
        OR (resource_type='table' AND table_id IS NOT NULL AND column_id IS NULL AND metric_id IS NULL AND dimension_id IS NULL)
        OR (resource_type='column' AND column_id IS NOT NULL AND metric_id IS NULL AND dimension_id IS NULL)
        OR (resource_type='metric' AND metric_id IS NOT NULL AND dimension_id IS NULL)
        OR (resource_type='dimension' AND dimension_id IS NOT NULL AND metric_id IS NULL)
    )
);

CREATE INDEX IF NOT EXISTS idx_role_data_access_role ON role_data_access(role_id);
CREATE INDEX IF NOT EXISTS idx_role_data_access_source ON role_data_access(source_id);
CREATE INDEX IF NOT EXISTS idx_role_data_access_table ON role_data_access(table_id);
CREATE INDEX IF NOT EXISTS idx_role_data_access_column ON role_data_access(column_id);

CREATE TABLE IF NOT EXISTS user_data_access_overrides (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    effect TEXT NOT NULL CHECK (effect IN ('allow','deny')),
    resource_type TEXT NOT NULL CHECK (
        resource_type IN ('all','source','table','column','metric','dimension')
    ),
    source_id UUID REFERENCES metadata_sources(id) ON DELETE CASCADE,
    table_id UUID REFERENCES metadata_tables(id) ON DELETE CASCADE,
    column_id UUID REFERENCES metadata_columns(id) ON DELETE CASCADE,
    metric_id UUID REFERENCES semantic_metrics(id) ON DELETE CASCADE,
    dimension_id UUID REFERENCES semantic_dimensions(id) ON DELETE CASCADE,
    can_query BOOLEAN NOT NULL DEFAULT true,
    can_view_detail BOOLEAN NOT NULL DEFAULT false,
    can_export BOOLEAN NOT NULL DEFAULT false,
    row_filter_json JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (
        (resource_type='all' AND source_id IS NULL AND table_id IS NULL AND column_id IS NULL AND metric_id IS NULL AND dimension_id IS NULL)
        OR (resource_type='source' AND source_id IS NOT NULL AND table_id IS NULL AND column_id IS NULL AND metric_id IS NULL AND dimension_id IS NULL)
        OR (resource_type='table' AND table_id IS NOT NULL AND column_id IS NULL AND metric_id IS NULL AND dimension_id IS NULL)
        OR (resource_type='column' AND column_id IS NOT NULL AND metric_id IS NULL AND dimension_id IS NULL)
        OR (resource_type='metric' AND metric_id IS NOT NULL AND dimension_id IS NULL)
        OR (resource_type='dimension' AND dimension_id IS NOT NULL AND metric_id IS NULL)
    )
);

CREATE INDEX IF NOT EXISTS idx_user_data_access_user ON user_data_access_overrides(user_id);

GRANT SELECT, INSERT, UPDATE, DELETE ON
    data_access_settings,
    role_data_access,
    user_data_access_overrides
TO ryze_app;

COMMIT;

SELECT enforcement_mode FROM data_access_settings WHERE id=1;

SELECT table_name
FROM information_schema.tables
WHERE table_schema='public'
  AND table_name IN ('data_access_settings','role_data_access','user_data_access_overrides')
ORDER BY table_name;
