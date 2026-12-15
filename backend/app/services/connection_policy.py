"""Tenant-local policy, checked before personal credential or metadata use."""
from sqlalchemy import text


def policy_connections(db):
    return db.execute(text("SELECT id, config FROM data_source_connections WHERE platform='databricks' AND is_active=true ORDER BY created_at DESC")).mappings().all()


def personal_databricks_allowed(db):
    rows = policy_connections(db)
    # Absent, malformed or ambiguous configuration cannot authorize an override.
    config = rows[0].get('config') if len(rows) == 1 else None
    return isinstance(config, dict) and config.get('allow_personal_databricks') is True


def metadata_source_key(db, user_id):
    return f'user:{user_id}' if user_id and personal_databricks_allowed(db) else 'shared'
