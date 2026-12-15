-- Analytix Studio - Phase 8F
-- Automatic Calculated KPI Suggestions
--
-- RUN IN EACH TENANT DATABASE ONLY.
-- Current test: tenant_vantage_insurance
-- DO NOT run in ryze_infinity.

BEGIN;

CREATE TABLE IF NOT EXISTS semantic_kpi_suggestions (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    profile_id UUID NOT NULL REFERENCES semantic_profiles(id) ON DELETE CASCADE,

    kpi_key TEXT NOT NULL,
    display_name TEXT NOT NULL,
    description TEXT,

    numerator_metric_id UUID NOT NULL REFERENCES semantic_metrics(id) ON DELETE CASCADE,
    denominator_metric_id UUID NOT NULL REFERENCES semantic_metrics(id) ON DELETE CASCADE,

    formula_type TEXT NOT NULL DEFAULT 'percentage'
        CHECK (formula_type IN ('ratio','percentage')),
    formula_expression TEXT NOT NULL,

    confidence NUMERIC(5,4) NOT NULL DEFAULT 0.70
        CHECK (confidence >= 0 AND confidence <= 1),

    reason TEXT,

    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','approved','rejected')),

    approved_metric_id UUID REFERENCES semantic_metrics(id) ON DELETE SET NULL,

    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    UNIQUE(profile_id, kpi_key, numerator_metric_id, denominator_metric_id)
);

CREATE INDEX IF NOT EXISTS idx_semantic_kpi_suggestions_status
ON semantic_kpi_suggestions(profile_id, status);

GRANT SELECT, INSERT, UPDATE, DELETE ON semantic_kpi_suggestions TO ryze_app;

COMMIT;

SELECT table_name
FROM information_schema.tables
WHERE table_schema='public'
  AND table_name='semantic_kpi_suggestions';
