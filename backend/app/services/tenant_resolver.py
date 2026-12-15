"""
Tenant Resolver
================
Given "this is user X, logged in for tenant Y," this module looks up
everything the rest of the app needs to know: which company they belong
to, what industry that company is in, what roles the user has, and what
permissions those roles grant.

Nothing about a specific company or role is hardcoded here — it's all
read from the database.
"""
from dataclasses import dataclass
from typing import List, Optional
from sqlalchemy.orm import Session
from sqlalchemy import text

from app.database import get_platform_tenant
from app.services.role_catalog import apply_restrictive_feature_overrides


@dataclass
class TenantContext:
    """Everything the rest of the app needs to know about 'who is asking.'"""
    user_id: str
    display_name: str
    email: str
    tenant_id: str
    # Kept in the public context for frontend compatibility. With one
    # database per tenant this is no longer used for search_path routing.
    schema_name: str
    tenant_name: str
    industry: str
    roles: List[str]
    permissions: List[str]

    def has_permission(self, code: str) -> bool:
        return code in self.permissions


def resolve_platform_admin_context(db: Session, admin_id: str) -> Optional[TenantContext]:
    row = db.execute(
        text(
            "SELECT id, email, display_name, is_active "
            "FROM platform_admins WHERE id = :admin_id"
        ),
        {"admin_id": admin_id},
    ).mappings().first()
    if not row or not row["is_active"]:
        return None
    return TenantContext(
        user_id=str(row["id"]),
        display_name=row["display_name"],
        email=row["email"],
        tenant_id="00000000-0000-0000-0000-000000000000",
        schema_name="public",
        tenant_name="Ryze Infinity (Platform)",
        industry="internal",
        roles=["Platform Super Admin"],
        permissions=["platform:manage"],
    )


def resolve_tenant_context(db: Session, user_id: str, tenant_id: str) -> Optional[TenantContext]:
    user = db.execute(
        text("SELECT id, display_name, email, is_active FROM users WHERE id = :user_id"),
        {"user_id": user_id},
    ).mappings().first()
    tenant = get_platform_tenant(tenant_id)
    if user is None or tenant is None or not tenant["is_active"]:
        return None

    if not user["is_active"]:
        return None

    role_rows = db.execute(
        text(
            "SELECT DISTINCT r.name, p.code "
            "FROM users u "
            "JOIN user_roles ur ON ur.user_id = u.id "
            "JOIN roles r ON r.id = ur.role_id "
            "JOIN role_permissions rp ON rp.role_id = r.id "
            "JOIN permissions p ON p.id = rp.permission_id "
            "WHERE u.id = :user_id"
        ),
        {"user_id": user_id},
    ).mappings().all()

    raw_role_names = sorted({row["name"] for row in role_rows})
    role_names = [name for name in raw_role_names if not name.startswith("Custom —")]
    if not role_names and raw_role_names:
        # Never expose an internal UUID-bearing implementation role in the UI.
        # Legacy users can be reassigned to a domain role by Super Admin.
        role_names = ["Custom Access (Legacy)"]

    base_permissions = {row["code"] for row in role_rows}
    permission_codes = set(base_permissions)

    # Manage Tabs is a restrictive overlay on top of role permissions. It can
    # remove a user-facing feature for one person, but it never grants a code
    # that their role did not already contain. Older tenant DBs that have not
    # yet run the RBAC migration simply have no override table and retain their
    # role permissions until migration is applied.
    table_exists = db.execute(
        text("SELECT to_regclass('public.user_feature_overrides') IS NOT NULL")
    ).scalar()
    if table_exists:
        overrides = db.execute(
            text("SELECT permission_code, enabled FROM user_feature_overrides WHERE user_id=:user_id"),
            {"user_id": user_id},
        ).mappings().all()
        permission_codes = apply_restrictive_feature_overrides(
            base_permissions,
            ((str(row["permission_code"]), bool(row["enabled"])) for row in overrides),
        )

    permission_codes = sorted(permission_codes)

    return TenantContext(
        user_id=str(user["id"]),
        display_name=user["display_name"],
        email=user["email"],
        tenant_id=str(tenant["id"]),
        schema_name="public",
        tenant_name=tenant["name"],
        industry=tenant["industry"],
        roles=role_names,
        permissions=permission_codes,
    )
