-- Run in EACH tenant database. Do NOT run in ryze_infinity.
BEGIN;

CREATE TABLE IF NOT EXISTS analysis_runs (
    id UUID PRIMARY KEY,
    user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    question TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('running','completed','failed','blocked')),
    provider TEXT,
    source_type TEXT,
    source_id UUID,
    semantic_plan JSONB,
    public_query_fingerprint TEXT,
    row_count INTEGER,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    error_stage TEXT,
    error_message TEXT
);

CREATE INDEX IF NOT EXISTS idx_analysis_runs_user_started
ON analysis_runs(user_id, started_at DESC);

CREATE TABLE IF NOT EXISTS analysis_steps (
    id BIGSERIAL PRIMARY KEY,
    analysis_id UUID NOT NULL REFERENCES analysis_runs(id) ON DELETE CASCADE,
    step_order INTEGER NOT NULL,
    step_name TEXT NOT NULL,
    status TEXT NOT NULL,
    duration_ms INTEGER,
    detail JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS lineage_events (
    id BIGSERIAL PRIMARY KEY,
    analysis_id UUID NOT NULL REFERENCES analysis_runs(id) ON DELETE CASCADE,
    source_id UUID,
    dataset_id UUID,
    field_ids JSONB,
    metric_ids JSONB,
    dimension_ids JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS data_quality_results (
    id BIGSERIAL PRIMARY KEY,
    analysis_id UUID NOT NULL REFERENCES analysis_runs(id) ON DELETE CASCADE,
    check_name TEXT NOT NULL,
    status TEXT NOT NULL,
    detail JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

GRANT SELECT, INSERT, UPDATE ON analysis_runs TO ryze_app;
GRANT SELECT, INSERT ON analysis_steps, lineage_events, data_quality_results TO ryze_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO ryze_app;

COMMIT;
