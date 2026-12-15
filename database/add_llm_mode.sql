-- Run this once in each EXISTING tenant database that should use the new LLM modes.
-- Example for the current demo: tenant_vantage_insurance

ALTER TABLE public.user_credentials
    ADD COLUMN IF NOT EXISTS llm_mode TEXT NOT NULL DEFAULT 'platform';

ALTER TABLE public.user_credentials
    DROP CONSTRAINT IF EXISTS user_credentials_llm_mode_check;

ALTER TABLE public.user_credentials
    ADD CONSTRAINT user_credentials_llm_mode_check
    CHECK (llm_mode IN ('platform', 'user_only', 'user_with_fallback'));

UPDATE public.user_credentials
SET llm_mode = CASE
    WHEN llm_api_key_secret_ref IS NOT NULL THEN 'user_with_fallback'
    ELSE 'platform'
END
WHERE llm_mode IS NULL OR llm_mode NOT IN ('platform', 'user_only', 'user_with_fallback');
