"""Fail-closed eligibility for the optional, organization-managed Genie engine.

No customer identifiers or secrets are returned by the public capability view.
This increment supports one active organization source. Multiple sources require
an explicit selector in a subsequent increment; they are never guessed here.
"""
from __future__ import annotations


class EngineUnavailable(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def genie_eligibility(permissions, connections):
    """Pure policy decision, also exercised by offline security tests."""
    permissions = set(permissions)
    if 'platform:manage' in permissions:
        return 'platform_context'
    if 'genie:access' not in permissions:
        return 'permission_denied'
    if not connections:
        return 'no_organization_connection'
    if len(connections) != 1:
        return 'source_selection_required'
    row = connections[0]
    if row.get('platform') != 'databricks':
        return 'unsupported_source'
    config = row.get('config') or {}
    if config.get('genie_enabled') is not True:
        return 'tenant_disabled'
    if not config.get('genie_space_id'):
        return 'space_not_configured'
    if config.get('auth_method', 'pat') in ('oauth_m2m', 'workload_identity') and 'genie' not in config.get('oauth_scopes', ['sql']):
        return 'scope_not_allowed'
    if (not row.get('secret_ref') and not (config.get('auth_method') == 'workload_identity' and config.get('federation_profile_id'))) or not config.get('host') or not config.get('warehouse_id'):
        return 'connection_incomplete'
    return None


def organization_connections(db):
    from sqlalchemy import text
    return [dict(r) for r in db.execute(text(
        'SELECT id, platform, config, secret_ref FROM data_source_connections '
        'WHERE is_active=true ORDER BY created_at DESC'
    )).mappings().all()]


def approved_genie_client(db, ctx):
    """Resolve exactly the approved shared identity, never personal overrides."""
    from app.services.organization_auth import organization_client, OrganizationAuthError

    # Deny platform and unauthorized contexts before reading tenant source data.
    if ctx.has_permission('platform:manage') or not ctx.has_permission('genie:access'):
        raise EngineUnavailable('permission_denied')
    rows = organization_connections(db)
    reason = genie_eligibility(ctx.permissions, rows)
    if reason:
        raise EngineUnavailable(reason)
    try:
        return organization_client(db, rows[0], tenant_id=ctx.tenant_id)
    except OrganizationAuthError:
        raise EngineUnavailable('credential_unavailable') from None
