-- Run in EACH tenant DB only.
BEGIN;

CREATE TABLE IF NOT EXISTS observability_events (
    id BIGSERIAL PRIMARY KEY,
    analysis_id UUID,
    user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    component TEXT NOT NULL,
    event_name TEXT NOT NULL,
    duration_ms INTEGER,
    status TEXT NOT NULL,
    provider TEXT,
    token_input INTEGER,
    token_output INTEGER,
    estimated_cost NUMERIC(18,8),
    detail JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_observability_created
ON observability_events(created_at DESC);

CREATE INDEX IF NOT EXISTS idx_observability_analysis
ON observability_events(analysis_id);

GRANT SELECT, INSERT ON observability_events TO ryze_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO ryze_app;
COMMIT;
