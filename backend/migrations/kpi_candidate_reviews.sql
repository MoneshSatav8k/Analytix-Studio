-- Run ONLY against each tenant database, not the platform database.
CREATE TABLE IF NOT EXISTS kpi_candidate_reviews (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  proposal_key text NOT NULL,
  decision text NOT NULL CHECK (decision IN ('accept_for_validation','reject')),
  notes text NOT NULL,
  reviewed_by uuid NOT NULL,
  reviewed_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_kpi_candidate_reviews_key ON kpi_candidate_reviews(proposal_key,reviewed_at DESC);
-- Tenant isolation is provided by the selected tenant DB; never migrate this table into platform DB.
