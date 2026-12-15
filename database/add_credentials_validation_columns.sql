-- Add validation metadata to tenant-local credential records.
-- Run once in every tenant database as its owner/superuser.

ALTER TABLE user_credentials
    ADD COLUMN IF NOT EXISTS last_validated_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS last_validation_ok BOOLEAN;

GRANT SELECT, INSERT, UPDATE, DELETE
ON user_credentials TO ryze_app;