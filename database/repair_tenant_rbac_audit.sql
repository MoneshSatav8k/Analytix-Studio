-- Run once on EVERY tenant database.
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE TABLE IF NOT EXISTS permissions (id UUID PRIMARY KEY DEFAULT uuid_generate_v4(), code TEXT NOT NULL UNIQUE, description TEXT NOT NULL);
INSERT INTO permissions(code,description) VALUES
 ('data:query','Ask natural-language questions against company data'),('genie:access','Use the Genie tab'),('tenant:manage','Manage Use Cases and business glossary'),('audit:view','View governance/activity'),('governance:manage','Approve/reject/hold HITL cases'),('dashboard:manage','Manage dashboards') ON CONFLICT(code) DO NOTHING;
CREATE TABLE IF NOT EXISTS roles (id UUID PRIMARY KEY DEFAULT uuid_generate_v4(), name TEXT NOT NULL UNIQUE, description TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS role_permissions (role_id UUID NOT NULL REFERENCES roles(id) ON DELETE CASCADE, permission_id UUID NOT NULL REFERENCES permissions(id) ON DELETE CASCADE, PRIMARY KEY(role_id,permission_id));
CREATE TABLE IF NOT EXISTS user_roles (user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE, role_id UUID NOT NULL REFERENCES roles(id) ON DELETE CASCADE, PRIMARY KEY(user_id,role_id));
CREATE TABLE IF NOT EXISTS audit_log (id UUID PRIMARY KEY DEFAULT uuid_generate_v4(), user_id UUID REFERENCES users(id) ON DELETE SET NULL, action TEXT NOT NULL, details JSONB NOT NULL DEFAULT '{}'::jsonb, created_at TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS audit_log_created_at_idx ON audit_log(created_at DESC);
CREATE INDEX IF NOT EXISTS audit_log_user_id_idx ON audit_log(user_id);
INSERT INTO roles(name,description) VALUES('Team Member','Default tenant role') ON CONFLICT(name) DO NOTHING;
INSERT INTO role_permissions(role_id,permission_id) SELECT r.id,p.id FROM roles r CROSS JOIN permissions p WHERE r.name='Team Member' ON CONFLICT DO NOTHING;
INSERT INTO user_roles(user_id,role_id) SELECT u.id,r.id FROM users u CROSS JOIN roles r WHERE r.name='Team Member' AND NOT EXISTS (SELECT 1 FROM user_roles ur WHERE ur.user_id=u.id) ON CONFLICT DO NOTHING;
