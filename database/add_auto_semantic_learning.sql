-- Analytix Studio - Phase 8
-- Automated Semantic Onboarding + Self-Learning Business Dictionary
--
-- RUN IN EACH TENANT DATABASE ONLY.
-- Current test DB: tenant_vantage_insurance
-- DO NOT run in ryze_infinity.

BEGIN;

CREATE TABLE IF NOT EXISTS semantic_onboarding_suggestions (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    profile_id UUID NOT NULL REFERENCES semantic_profiles(id) ON DELETE CASCADE,

    source_type TEXT NOT NULL CHECK (source_type IN ('metadata_table','metadata_column')),
    source_id UUID NOT NULL,

    suggestion_type TEXT NOT NULL CHECK (
        suggestion_type IN ('metric','dimension','entity','date','identifier','boolean','other')
    ),

    business_name TEXT NOT NULL,
    internal_key TEXT NOT NULL,
    description TEXT,
    suggested_config JSONB NOT NULL DEFAULT '{}'::jsonb,

    confidence NUMERIC(5,4) NOT NULL DEFAULT 0.60
        CHECK (confidence >= 0 AND confidence <= 1),

    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','approved','rejected')),

    approved_concept_id UUID REFERENCES semantic_concepts(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    UNIQUE(profile_id, source_type, source_id, suggestion_type)
);

CREATE INDEX IF NOT EXISTS idx_semantic_suggestions_status
ON semantic_onboarding_suggestions(profile_id, status);


CREATE TABLE IF NOT EXISTS semantic_term_learning (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    profile_id UUID NOT NULL REFERENCES semantic_profiles(id) ON DELETE CASCADE,
    concept_id UUID NOT NULL REFERENCES semantic_concepts(id) ON DELETE CASCADE,

    term TEXT NOT NULL,
    normalized_term TEXT NOT NULL,

    status TEXT NOT NULL DEFAULT 'suggested'
        CHECK (status IN ('suggested','learned','approved','rejected')),

    confidence NUMERIC(5,4) NOT NULL DEFAULT 0.50
        CHECK (confidence >= 0 AND confidence <= 1),

    usage_count INTEGER NOT NULL DEFAULT 1 CHECK (usage_count >= 0),
    confirmed_count INTEGER NOT NULL DEFAULT 0 CHECK (confirmed_count >= 0),

    source TEXT NOT NULL DEFAULT 'question'
        CHECK (source IN ('question','metadata','admin','system')),

    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    approved_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    UNIQUE(profile_id, concept_id, normalized_term)
);

CREATE INDEX IF NOT EXISTS idx_semantic_term_learning_lookup
ON semantic_term_learning(profile_id, normalized_term, status);

GRANT SELECT, INSERT, UPDATE, DELETE ON
    semantic_onboarding_suggestions,
    semantic_term_learning
TO ryze_app;

COMMIT;

SELECT table_name
FROM information_schema.tables
WHERE table_schema='public'
  AND table_name IN (
    'semantic_onboarding_suggestions',
    'semantic_term_learning'
  )
ORDER BY table_name;
