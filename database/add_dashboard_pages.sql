-- Run in EACH tenant DB only.
BEGIN;

CREATE TABLE IF NOT EXISTS dashboard_pages (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE pinned_items
    ADD COLUMN IF NOT EXISTS dashboard_page_id UUID REFERENCES dashboard_pages(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS visualization_config JSONB,
    ADD COLUMN IF NOT EXISTS layout_config JSONB;

CREATE INDEX IF NOT EXISTS idx_dashboard_pages_user
ON dashboard_pages(user_id, sort_order, created_at);

GRANT SELECT, INSERT, UPDATE, DELETE ON dashboard_pages TO ryze_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON pinned_items TO ryze_app;

COMMIT;
