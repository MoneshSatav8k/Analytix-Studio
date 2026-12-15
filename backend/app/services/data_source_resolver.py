"""
Data Source Resolver
======================
Given a tenant, finds out which data platform they're connected to and
builds a ready-to-use client for it — automatically, based on who's
logged in. No one has to pick a company or a workspace; it's resolved
from the database, the same way the tenant/role/permissions already are.

The actual secret (the Databricks token) is NEVER stored in plaintext in
the database. Persisted credentials use an opaque `secret_ref` resolved
by the configured secret store; session-only credentials stay in process
memory for the authenticated session.
"""
import os
from sqlalchemy.orm import Session
from sqlalchemy import text

from app.services.databricks_client import DatabricksClient
from app.services.local_gold_client import LocalGoldClient
from app.services.credential_session_cache import get_session_credentials


class DataSourceNotConfigured(Exception):
    """Raised when the current tenant has no active connection for the
    requested platform — e.g. logging in as a company that hasn't been
    set up with Databricks yet."""
    pass


class SecretNotFound(Exception):
    """Raised when a connection points at a secret (secret_ref) that
    isn't actually set anywhere the app can find it."""
    pass


def get_databricks_client_for_tenant(db: Session, tenant_id: str) -> "DatabricksClient | LocalGoldClient":
    """
    Looks up the CALLING TENANT'S OWN data connection (Row-Level Security
    on data_source_connections means this query physically cannot see
    another tenant's row, even though it doesn't filter by tenant_id
    itself — same pattern as /admin/tenants).

    Returns either a real DatabricksClient or a LocalGoldClient depending
    on the tenant's `platform` — everything downstream (chat.py, Genie,
    schema_context.py) calls the same methods on either one and neither
    knows or cares which it got. Swapping a tenant from the local demo
    dataset to a real Databricks workspace later is exactly one UPDATE
    to this row's `platform` column.
    """
    row = db.execute(
        text(
            """
            SELECT platform, config, secret_ref
            FROM data_source_connections
            WHERE platform IN ('databricks', 'local_demo') AND is_active = true
            ORDER BY created_at DESC LIMIT 1
            """
        )
    ).mappings().first()

    if row is None:
        raise DataSourceNotConfigured(
            "Your company doesn't have a data connection set up yet."
        )

    config = row["config"]

    if row["platform"] == "local_demo":
        return LocalGoldClient(schema=config.get("schema", "gold_demo"))

    from app.services.organization_auth import organization_client, OrganizationAuthError
    try:
        return organization_client(db, row, tenant_id=tenant_id)
    except OrganizationAuthError:
        raise DataSourceNotConfigured("Organization authentication is incomplete or unavailable. Contact your Tenant Admin.") from None


def get_databricks_client_for_user(
    db: Session, tenant_id: str, user_id: str, session_token: str | None = None
) -> "DatabricksClient | LocalGoldClient":
    """Personal identity overrides require current Tenant Admin opt-in."""
    from app.services.connection_policy import personal_databricks_allowed
    if not personal_databricks_allowed(db):
        return get_databricks_client_for_tenant(db, tenant_id)

    if session_token:
        session_creds = get_session_credentials(session_token)
        if session_creds and session_creds.get("databricks_host") and session_creds.get("databricks_pat"):
            return DatabricksClient(
                host=session_creds["databricks_host"],
                token=session_creds["databricks_pat"],
                warehouse_id=session_creds.get("databricks_warehouse_id", ""),
                genie_space_id=session_creds.get("databricks_genie_space_id"),
                catalog=session_creds.get("databricks_catalog"),
                schema=session_creds.get("databricks_schema"),
            )

    row = db.execute(
        text(
            """
            SELECT databricks_host, databricks_warehouse_id, databricks_genie_space_id,
                   databricks_catalog, databricks_schema, databricks_pat_secret_ref
            FROM user_credentials
            WHERE user_id = :user_id
            """
        ),
        {"user_id": user_id},
    ).mappings().first()

    has_personal_databricks = bool(
        row and row["databricks_host"] and row["databricks_warehouse_id"] and row["databricks_pat_secret_ref"]
    )
    if not has_personal_databricks:
        return get_databricks_client_for_tenant(db, tenant_id)

    from app.services.secret_store import get_secret_store, SecretStoreError

    try:
        store = get_secret_store(db)
        token = store.retrieve(row["databricks_pat_secret_ref"])
    except SecretStoreError as e:
        raise SecretNotFound(f"Could not retrieve your personal Databricks credential: {e}")

    return DatabricksClient(
        host=row["databricks_host"],
        token=token,
        warehouse_id=row["databricks_warehouse_id"],
        genie_space_id=row["databricks_genie_space_id"],
        catalog=row["databricks_catalog"],
        schema=row["databricks_schema"],
    )


def get_llm_override_for_user(db: Session, user_id: str) -> tuple[str, str | None, str | None]:
    """Return the user's LLM mode plus optional BYOK credentials.

    tuple = (mode, provider_name, api_key)
      platform           -> use only Analytix/platform configured providers
      user_only          -> use only the user's own API key
      user_with_fallback -> try user key first, then Analytix platform fallback

    Raw keys never leave the backend.
    """
    row = db.execute(
        text("SELECT llm_mode, llm_provider, llm_api_key_secret_ref FROM user_credentials WHERE user_id = :user_id"),
        {"user_id": user_id},
    ).mappings().first()

    if not row:
        return ("platform", None, None)

    mode = row["llm_mode"] or "platform"
    provider_name = row["llm_provider"]
    secret_ref = row["llm_api_key_secret_ref"]

    if mode == "platform":
        return ("platform", None, None)

    if not provider_name or not secret_ref:
        return (mode, provider_name, None)

    from app.services.secret_store import get_secret_store, SecretStoreError
    try:
        store = get_secret_store(db)
        api_key = store.retrieve(secret_ref)
    except SecretStoreError:
        api_key = None

    return (mode, provider_name, api_key)
