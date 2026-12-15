-- Execute only inside EACH tenant database (e.g. tenant_vantage_insurance).
-- Never install in platform database. Additive migration; no existing reviews deleted.
CREATE TABLE IF NOT EXISTS public.kpi_certifications (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  proposal_key text NOT NULL,
  version integer NOT NULL CHECK(version > 0),
  status text NOT NULL CHECK(status IN ('certified','revoked')),
  display_name text NOT NULL,
  formula_description text NOT NULL,
  candidate_fields jsonb NOT NULL,
  mapping_sha256 text NOT NULL,
  evidence jsonb NOT NULL,
  decision_note text NOT NULL,
  certified_by uuid NOT NULL,
  certified_at timestamptz NOT NULL DEFAULT now(),
  revoked_by uuid,
  revoked_at timestamptz,
  revoke_reason text,
  UNIQUE(proposal_key, version)
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_kpi_certifications_one_active
ON public.kpi_certifications(proposal_key) WHERE status='certified';
CREATE INDEX IF NOT EXISTS ix_kpi_certifications_key_version
ON public.kpi_certifications(proposal_key,version DESC);

CREATE TABLE IF NOT EXISTS public.kpi_certification_decisions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  proposal_key text NOT NULL,
  decision text NOT NULL CHECK(decision IN ('certify','request_changes','reject')),
  notes text NOT NULL,
  mapping_sha256 text NOT NULL,
  actor_id uuid NOT NULL,
  evidence jsonb NOT NULL,
  decided_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_kpi_certification_decisions_key
ON public.kpi_certification_decisions(proposal_key,decided_at DESC);
