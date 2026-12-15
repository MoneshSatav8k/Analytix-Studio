-- Run once on the PLATFORM database.
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE TABLE IF NOT EXISTS platform_audit_index (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    user_id UUID,
    action TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS platform_audit_tenant_idx ON platform_audit_index(tenant_id);
CREATE INDEX IF NOT EXISTS platform_audit_user_idx ON platform_audit_index(user_id);
CREATE INDEX IF NOT EXISTS platform_audit_time_idx ON platform_audit_index(created_at DESC);
