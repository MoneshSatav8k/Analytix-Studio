-- Analytix Studio - Phase 5A FIXED
-- Tenant Semantic Control Plane
-- Run inside each tenant database only.

BEGIN;

CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

CREATE TABLE IF NOT EXISTS semantic_profiles (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    profile_name TEXT NOT NULL DEFAULT 'default',
    domain TEXT,
    subdomain TEXT,
    country_code TEXT,
    locale TEXT,
    currency_code TEXT,
    timezone_name TEXT,
    regulatory_profile TEXT,
    is_active BOOLEAN NOT NULL DEFAULT true,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(profile_name)
);

CREATE TABLE IF NOT EXISTS semantic_concepts (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    profile_id UUID NOT NULL REFERENCES semantic_profiles(id) ON DELETE CASCADE,
    concept_key TEXT NOT NULL,
    display_name TEXT NOT NULL,
    concept_type TEXT NOT NULL CHECK (
        concept_type IN ('metric','dimension','entity','date','identifier','boolean','other')
    ),
    description TEXT,
    scope_type TEXT NOT NULL DEFAULT 'tenant' CHECK (
        scope_type IN ('global','domain','region','tenant','business_unit')
    ),
    scope_value TEXT,
    semantic_version INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','deprecated','draft')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_semantic_concepts_scope
ON semantic_concepts (
    profile_id,
    concept_key,
    scope_type,
    COALESCE(scope_value, '')
);

CREATE TABLE IF NOT EXISTS semantic_terms (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    profile_id UUID NOT NULL REFERENCES semantic_profiles(id) ON DELETE CASCADE,
    concept_id UUID NOT NULL REFERENCES semantic_concepts(id) ON DELETE CASCADE,
    term TEXT NOT NULL,
    normalized_term TEXT NOT NULL,
    language_code TEXT NOT NULL DEFAULT 'en',
    scope_type TEXT NOT NULL DEFAULT 'tenant' CHECK (
        scope_type IN ('global','domain','region','tenant','business_unit')
    ),
    scope_value TEXT,
    priority INTEGER NOT NULL DEFAULT 100,
    is_primary BOOLEAN NOT NULL DEFAULT false,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_semantic_terms_lookup
ON semantic_terms(profile_id, normalized_term, language_code);

CREATE TABLE IF NOT EXISTS semantic_metrics (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    profile_id UUID NOT NULL REFERENCES semantic_profiles(id) ON DELETE CASCADE,
    concept_id UUID NOT NULL REFERENCES semantic_concepts(id) ON DELETE CASCADE,
    metric_key TEXT NOT NULL,
    display_name TEXT NOT NULL,
    description TEXT,
    formula_expression TEXT,
    aggregation_type TEXT CHECK (
        aggregation_type IS NULL OR aggregation_type IN
        ('sum','avg','min','max','count','count_distinct','ratio','derived','custom')
    ),
    unit_type TEXT,
    format_pattern TEXT,
    numerator_concept_key TEXT,
    denominator_concept_key TEXT,
    default_time_grain TEXT,
    scope_type TEXT NOT NULL DEFAULT 'tenant' CHECK (
        scope_type IN ('global','domain','region','tenant','business_unit')
    ),
    scope_value TEXT,
    semantic_version INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','deprecated','draft')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_semantic_metrics_scope
ON semantic_metrics (
    profile_id,
    metric_key,
    scope_type,
    COALESCE(scope_value, '')
);

CREATE TABLE IF NOT EXISTS semantic_dimensions (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    profile_id UUID NOT NULL REFERENCES semantic_profiles(id) ON DELETE CASCADE,
    concept_id UUID NOT NULL REFERENCES semantic_concepts(id) ON DELETE CASCADE,
    dimension_key TEXT NOT NULL,
    display_name TEXT NOT NULL,
    description TEXT,
    data_category TEXT,
    scope_type TEXT NOT NULL DEFAULT 'tenant' CHECK (
        scope_type IN ('global','domain','region','tenant','business_unit')
    ),
    scope_value TEXT,
    semantic_version INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','deprecated','draft')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_semantic_dimensions_scope
ON semantic_dimensions (
    profile_id,
    dimension_key,
    scope_type,
    COALESCE(scope_value, '')
);

CREATE TABLE IF NOT EXISTS semantic_bindings (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    profile_id UUID NOT NULL REFERENCES semantic_profiles(id) ON DELETE CASCADE,
    concept_id UUID NOT NULL REFERENCES semantic_concepts(id) ON DELETE CASCADE,
    metadata_table_id UUID REFERENCES metadata_tables(id) ON DELETE CASCADE,
    metadata_column_id UUID REFERENCES metadata_columns(id) ON DELETE CASCADE,
    binding_role TEXT NOT NULL DEFAULT 'primary' CHECK (
        binding_role IN ('primary','numerator','denominator','filter','join','derived')
    ),
    confidence NUMERIC(5,4) NOT NULL DEFAULT 1.0,
    approved BOOLEAN NOT NULL DEFAULT false,
    approved_by UUID REFERENCES users(id) ON DELETE SET NULL,
    approved_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS semantic_relationships (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    profile_id UUID NOT NULL REFERENCES semantic_profiles(id) ON DELETE CASCADE,
    from_concept_id UUID NOT NULL REFERENCES semantic_concepts(id) ON DELETE CASCADE,
    to_concept_id UUID NOT NULL REFERENCES semantic_concepts(id) ON DELETE CASCADE,
    relationship_type TEXT NOT NULL CHECK (
        relationship_type IN ('one_to_one','one_to_many','many_to_one','many_to_many','derived','hierarchy')
    ),
    allowed BOOLEAN NOT NULL DEFAULT true,
    join_risk TEXT NOT NULL DEFAULT 'normal' CHECK (
        join_risk IN ('normal','fanout','many_to_many','restricted')
    ),
    description TEXT,
    semantic_version INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(profile_id, from_concept_id, to_concept_id, relationship_type)
);

CREATE TABLE IF NOT EXISTS semantic_compatibility (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    profile_id UUID NOT NULL REFERENCES semantic_profiles(id) ON DELETE CASCADE,
    metric_id UUID NOT NULL REFERENCES semantic_metrics(id) ON DELETE CASCADE,
    dimension_id UUID NOT NULL REFERENCES semantic_dimensions(id) ON DELETE CASCADE,
    is_allowed BOOLEAN NOT NULL DEFAULT true,
    requires_review BOOLEAN NOT NULL DEFAULT false,
    reason TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(profile_id, metric_id, dimension_id)
);

CREATE TABLE IF NOT EXISTS tenant_semantic_overrides (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    profile_id UUID NOT NULL REFERENCES semantic_profiles(id) ON DELETE CASCADE,
    object_type TEXT NOT NULL CHECK (
        object_type IN ('concept','metric','dimension','term','relationship','compatibility')
    ),
    object_key TEXT NOT NULL,
    business_unit TEXT,
    override_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    priority INTEGER NOT NULL DEFAULT 1000,
    is_active BOOLEAN NOT NULL DEFAULT true,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS semantic_versions (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    profile_id UUID NOT NULL REFERENCES semantic_profiles(id) ON DELETE CASCADE,
    version_number INTEGER NOT NULL,
    change_note TEXT,
    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(profile_id, version_number)
);

CREATE TABLE IF NOT EXISTS verified_queries (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    profile_id UUID NOT NULL REFERENCES semantic_profiles(id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    normalized_question TEXT,
    semantic_plan JSONB NOT NULL,
    semantic_version INTEGER NOT NULL,
    verification_status TEXT NOT NULL DEFAULT 'verified' CHECK (
        verification_status IN ('verified','deprecated','draft')
    ),
    verified_by UUID REFERENCES users(id) ON DELETE SET NULL,
    verified_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_verified_queries_normalized
ON verified_queries(profile_id, normalized_question);

INSERT INTO semantic_profiles(profile_name)
VALUES ('default')
ON CONFLICT (profile_name) DO NOTHING;

GRANT SELECT, INSERT, UPDATE, DELETE ON
    semantic_profiles,
    semantic_concepts,
    semantic_terms,
    semantic_metrics,
    semantic_dimensions,
    semantic_bindings,
    semantic_relationships,
    semantic_compatibility,
    tenant_semantic_overrides,
    semantic_versions,
    verified_queries
TO ryze_app;

COMMIT;

SELECT table_name
FROM information_schema.tables
WHERE table_schema='public'
  AND table_name IN (
    'semantic_profiles',
    'semantic_concepts',
    'semantic_terms',
    'semantic_metrics',
    'semantic_dimensions',
    'semantic_bindings',
    'semantic_relationships',
    'semantic_compatibility',
    'tenant_semantic_overrides',
    'semantic_versions',
    'verified_queries'
  )
ORDER BY table_name;
