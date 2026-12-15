"""Platform administration over the separate platform/tenant database model."""
from typing import Optional
import json
import secrets
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db, get_platform_tenant, get_tenant_engine, tenant_session
from app.services.rbac import require_permission
from app.services.tenant_resolver import TenantContext
from app.auth.password import hash_password
from app.services.tenant_provisioner import provision_tenant_database, deprovision_tenant_database, tenant_database_exists
from app.services.tenant_validation import canonical_tenant_name, canonical_industry
from app.services.role_catalog import (
    ADMIN_ONLY_PERMISSION_CODES,
    LEGACY_PERSONAL_ROLE_PREFIX,
    LEGACY_TEAM_MEMBER_ROLE,
    MANAGED_TAB_PERMISSIONS,
    TENANT_ADMIN_ROLE_KEY,
    TENANT_ADMIN_ROLE_NAME,
    default_role_name,
    validate_custom_role_permissions,
)

router = APIRouter(prefix="/admin", tags=["platform-admin"])
PLATFORM_TENANT_ID = "00000000-0000-0000-0000-000000000000"

def _strip(v):
    return v.strip() if isinstance(v, str) else v


def _audit_platform(db: Session, tenant_id: str | None, user_id: str | None, action: str):
    if tenant_id and tenant_id != PLATFORM_TENANT_ID:
        db.execute(text("INSERT INTO platform_audit_index (tenant_id, user_id, action) VALUES (:t, :u, :a)"),
                   {"t": tenant_id, "u": user_id, "a": action})
        db.commit()


def _tenant_exists(db: Session, tenant_id: str):
    row=db.execute(text("SELECT id,name,industry,db_name,is_active FROM tenants WHERE id=:id"),{"id":tenant_id}).mappings().first()
    if not row: raise HTTPException(404,"Tenant not found")
    return dict(row)

def _audit_archive_available(db: Session) -> bool:
    return bool(db.execute(text("SELECT to_regclass('public.tenant_audit_archive') IS NOT NULL")).scalar())


def _archive_tenant_history(db: Session, tenant: dict, include_tenant_database: bool) -> int:
    """Copy immutable audit history to the platform DB before tenant deletion.

    The archive intentionally has no FK to tenants, so deleting the tenant row
    cannot cascade into the retained audit trail. The operation is idempotent:
    source audit IDs are unique per archive source.
    """
    if not _audit_archive_available(db):
        raise RuntimeError(
            "tenant_audit_archive is not installed. Run database/tenant_audit_retention.sql before deleting tenants."
        )

    archived = 0

    # Preserve the lightweight platform audit index as well. These rows may
    # contain platform-admin activity that never existed inside tenant.audit_log.
    platform_rows = db.execute(text("""
        SELECT pai.id, pai.user_id, ud.email AS user_email, pai.action, pai.created_at
        FROM platform_audit_index pai
        LEFT JOIN user_directory ud
          ON ud.tenant_id = pai.tenant_id AND ud.user_id = pai.user_id
        WHERE pai.tenant_id = :tenant_id
        ORDER BY pai.created_at
    """), {"tenant_id": tenant["id"]}).mappings().all()

    for row in platform_rows:
        result = db.execute(text("""
            INSERT INTO tenant_audit_archive (
                archive_source, original_audit_id, tenant_id, tenant_name_snapshot,
                tenant_db_name_snapshot, user_id, user_email_snapshot,
                user_display_name_snapshot, action, details, event_created_at
            ) VALUES (
                'platform_index', :original_id, :tenant_id, :tenant_name,
                :db_name, :user_id, :user_email, NULL, :action,
                CAST(:details AS JSONB), :created_at
            )
            ON CONFLICT (archive_source, original_audit_id) DO NOTHING
        """), {
            "original_id": row["id"],
            "tenant_id": tenant["id"],
            "tenant_name": tenant["name"],
            "db_name": tenant["db_name"],
            "user_id": row["user_id"],
            "user_email": row["user_email"],
            "action": row["action"],
            "details": json.dumps({"summary_only": True}),
            "created_at": row["created_at"],
        })
        archived += max(result.rowcount or 0, 0)

    # When the physical DB still exists, preserve the full tenant-side audit
    # trail, including immutable user snapshots and event details, BEFORE DROP.
    if include_tenant_database:
        # Use the trusted db_name directly rather than tenant_session(), because
        # tenant_session intentionally refuses inactive tenants. Super Admin must
        # still be able to hard-delete a disabled tenant while preserving audit.
        tenant_engine = get_tenant_engine(tenant["db_name"])
        tenant_connection = tenant_engine.connect()
        td = Session(bind=tenant_connection)
        try:
            tenant_rows = td.execute(text("""
                SELECT
                    a.id, a.user_id, u.email AS user_email,
                    u.display_name AS user_display_name,
                    a.action, a.details, a.created_at
                FROM audit_log a
                LEFT JOIN users u ON u.id = a.user_id
                ORDER BY a.created_at
            """)).mappings().all()
        finally:
            td.rollback()
            td.close()
            tenant_connection.close()

        for row in tenant_rows:
            result = db.execute(text("""
                INSERT INTO tenant_audit_archive (
                    archive_source, original_audit_id, tenant_id, tenant_name_snapshot,
                    tenant_db_name_snapshot, user_id, user_email_snapshot,
                    user_display_name_snapshot, action, details, event_created_at
                ) VALUES (
                    'tenant_audit', :original_id, :tenant_id, :tenant_name,
                    :db_name, :user_id, :user_email, :user_display_name, :action,
                    CAST(:details AS JSONB), :created_at
                )
                ON CONFLICT (archive_source, original_audit_id) DO NOTHING
            """), {
                "original_id": row["id"],
                "tenant_id": tenant["id"],
                "tenant_name": tenant["name"],
                "db_name": tenant["db_name"],
                "user_id": row["user_id"],
                "user_email": row["user_email"],
                "user_display_name": row["user_display_name"],
                "action": row["action"],
                "details": json.dumps(row["details"] or {}, default=str),
                "created_at": row["created_at"],
            })
            archived += max(result.rowcount or 0, 0)

    return archived


def _archive_tenant_deleted_event(db: Session, tenant: dict, actor_user_id: str | None, database_dropped: bool, database_was_present: bool) -> None:
    db.execute(text("""
        INSERT INTO tenant_audit_archive (
            archive_source, original_audit_id, tenant_id, tenant_name_snapshot,
            tenant_db_name_snapshot, user_id, action, details, event_created_at
        ) VALUES (
            'tenant_lifecycle', NULL, :tenant_id, :tenant_name, :db_name,
            :actor_user_id, 'admin.tenant_deleted', CAST(:details AS JSONB), now()
        )
    """), {
        "tenant_id": tenant["id"],
        "tenant_name": tenant["name"],
        "db_name": tenant["db_name"],
        "actor_user_id": actor_user_id,
        "details": json.dumps({
            "database_was_present": database_was_present,
            "database_dropped": database_dropped,
            "tenant_database_audit_archived": database_was_present,
        }),
    })


def _find_user_tenant(db: Session, user_id: str):
    tenants=db.execute(text("SELECT id,name FROM tenants WHERE is_active=true ORDER BY name")).mappings().all()
    for t in tenants:
        try:
            with tenant_session(str(t["id"])) as td:
                row=td.execute(text("SELECT id,email,display_name,is_active,created_at,last_login_at FROM users WHERE id=:id"),{"id":user_id}).mappings().first()
                if row: return dict(row), dict(t)
        except Exception:
            continue
    return None, None


def _ensure_default_role(tenant_id: str):
    tenant = get_platform_tenant(tenant_id)
    if not tenant:
        raise HTTPException(404, "Tenant not found")
    with tenant_session(tenant_id) as td:
        role = td.execute(
            text("SELECT id FROM roles WHERE lower(name)=lower(:name) LIMIT 1"),
            {"name": default_role_name(tenant.get("industry"))},
        ).first()
        if not role:
            raise HTTPException(500, "Default domain role was not provisioned")
        return str(role[0])


def _base_user_permissions(td: Session, user_id: str) -> set[str]:
    rows = td.execute(
        text(
            "SELECT DISTINCT p.code FROM user_roles ur "
            "JOIN role_permissions rp ON rp.role_id=ur.role_id "
            "JOIN permissions p ON p.id=rp.permission_id "
            "WHERE ur.user_id=:user_id"
        ),
        {"user_id": user_id},
    ).scalars().all()
    return {str(code) for code in rows}


def _user_tab_access(td: Session, user_id: str) -> dict:
    base = _base_user_permissions(td, user_id)
    override_rows = td.execute(
        text("SELECT permission_code, enabled FROM user_feature_overrides WHERE user_id=:user_id"),
        {"user_id": user_id},
    ).mappings().all()
    overrides = {str(r["permission_code"]): bool(r["enabled"]) for r in override_rows}
    tabs = []
    effective = set(base)
    for code, label in MANAGED_TAB_PERMISSIONS.items():
        allowed_by_role = code in base
        enabled = allowed_by_role and overrides.get(code, True)
        if allowed_by_role and not enabled:
            effective.discard(code)
        tabs.append({
            "code": code,
            "label": label,
            "allowed_by_role": allowed_by_role,
            "enabled": enabled,
            "effective": enabled,
        })
    return {
        "tabs": tabs,
        "base_permissions": sorted(base),
        "effective_permissions": sorted(effective),
    }


@router.get("/companies")
def list_companies(ctx: TenantContext=Depends(require_permission("platform:manage")), db: Session=Depends(get_db)):
    # The platform registry is the source of truth for what Super Admin can
    # see.  pg_database is checked live only for health, so a tenant whose
    # physical database was deleted manually is NOT hidden: it remains visible
    # with database_status="missing" until Super Admin deliberately removes the
    # stale platform registration from the UI.
    rows=db.execute(text("""
        SELECT
            t.id, t.name, t.industry, t.is_active, t.created_at, t.db_name,
            (SELECT COUNT(*) FROM user_directory ud WHERE ud.tenant_id=t.id) AS user_count,
            (pd.datname IS NOT NULL) AS database_exists,
            CASE WHEN pd.datname IS NULL THEN 'missing' ELSE 'healthy' END AS database_status,
            CASE
                WHEN pd.datname IS NULL
                    THEN 'Tenant database is not present in PostgreSQL.'
                ELSE 'Tenant database is available.'
            END AS database_message
        FROM tenants t
        LEFT JOIN pg_database pd ON pd.datname=t.db_name
        ORDER BY t.name
    """)).mappings().all()
    return [dict(r) for r in rows]

class NewCompany(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    industry: str

    @model_validator(mode="before")
    @classmethod
    def reject_connection_fields(cls, value):
        # Pydantic's default extra-field errors echo the rejected input. An old
        # client might send a PAT here, so return a generic rejection instead.
        if isinstance(value, dict) and set(value) - {"name", "industry"}:
            raise HTTPException(422, "Tenant creation accepts company name and industry only")
        return value

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str):
        return canonical_tenant_name(value)

    @field_validator("industry")
    @classmethod
    def validate_industry(cls, value: str):
        return canonical_industry(value)


def _tenant_name_exists(db: Session, name: str, exclude_tenant_id: str | None = None) -> bool:
    params = {"name": name}
    sql_text = """
        SELECT 1
        FROM tenants
        WHERE lower(regexp_replace(btrim(name), '[[:space:]]+', ' ', 'g')) = lower(:name)
    """
    if exclude_tenant_id:
        sql_text += " AND id <> :exclude_id"
        params["exclude_id"] = exclude_tenant_id
    return db.execute(text(sql_text + " LIMIT 1"), params).first() is not None


@router.post("/companies")
def create_company(body: NewCompany, ctx: TenantContext=Depends(require_permission("platform:manage")), db: Session=Depends(get_db)):
    # Application-level check gives a useful 409 before PostgreSQL provisioning.
    # The database migration in this patch adds a second guard for concurrent calls.
    if _tenant_name_exists(db, body.name):
        raise HTTPException(status_code=409, detail=f'Tenant "{body.name}" already exists')

    tenant_id = str(uuid.uuid4())
    db_name: str | None = None
    try:
        db_name = provision_tenant_database(body.name, tenant_id, body.industry)
        db.execute(
            text("INSERT INTO tenants(id,name,industry,db_name,is_active) VALUES (:id,:name,:industry,:db_name,true)"),
            {"id": tenant_id, "name": body.name, "industry": body.industry, "db_name": db_name},
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        # A concurrent create may have won after our pre-check. Remove our
        # provisional DB before returning the duplicate error.
        if db_name:
            deprovision_tenant_database(db_name)
        raise HTTPException(status_code=409, detail=f'Tenant "{body.name}" already exists') from exc
    except Exception:
        db.rollback()
        if db_name:
            # Never silently leave an unregistered tenant database behind.
            deprovision_tenant_database(db_name)
        raise

    return {
        "id": tenant_id, "name": body.name, "industry": body.industry,
        "db_name": db_name, "connection_configured": False,
    }


class UpdateCompany(BaseModel):
    name: str
    industry: str

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str):
        return canonical_tenant_name(value)

    @field_validator("industry")
    @classmethod
    def validate_industry(cls, value: str):
        return canonical_industry(value)


@router.put("/companies/{tenant_id}")
def update_company(tenant_id: str, body: UpdateCompany, ctx: TenantContext=Depends(require_permission("platform:manage")), db: Session=Depends(get_db)):
    _tenant_exists(db, tenant_id)
    if _tenant_name_exists(db, body.name, exclude_tenant_id=tenant_id):
        raise HTTPException(status_code=409, detail=f'Tenant "{body.name}" already exists')
    try:
        db.execute(
            text("UPDATE tenants SET name=:name,industry=:industry WHERE id=:id"),
            {"id": tenant_id, "name": body.name, "industry": body.industry},
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=f'Tenant "{body.name}" already exists') from exc
    return {"id": tenant_id, "name": body.name, "industry": body.industry}


def _set_company_active(tenant_id, is_active, db):
    if tenant_id == PLATFORM_TENANT_ID and not is_active:
        raise HTTPException(400, "Cannot disable the internal platform tenant")
    _tenant_exists(db, tenant_id)
    db.execute(text("UPDATE tenants SET is_active=:active WHERE id=:id"), {"id": tenant_id, "active": is_active})
    db.commit()
    return {"id": tenant_id, "is_active": is_active}


@router.put("/companies/{tenant_id}/disable")
def disable_company(tenant_id: str, ctx: TenantContext=Depends(require_permission("platform:manage")), db: Session=Depends(get_db)):
    return _set_company_active(tenant_id, False, db)


@router.put("/companies/{tenant_id}/enable")
def enable_company(tenant_id: str, ctx: TenantContext=Depends(require_permission("platform:manage")), db: Session=Depends(get_db)):
    return _set_company_active(tenant_id, True, db)


@router.delete("/companies/{tenant_id}")
def delete_company(tenant_id: str, ctx: TenantContext=Depends(require_permission("platform:manage")), db: Session=Depends(get_db)):
    if tenant_id == PLATFORM_TENANT_ID:
        raise HTTPException(400, "Cannot delete the internal platform tenant")

    tenant = _tenant_exists(db, tenant_id)

    # Determine health first. A manually-deleted database is a supported cleanup
    # state: Super Admin must still be able to remove the stale platform row.
    try:
        database_was_present = tenant_database_exists(tenant["db_name"])
    except Exception as exc:
        raise HTTPException(500, f'Could not verify tenant database "{tenant["db_name"]}".') from exc

    # Audit is the ONLY tenant data retained after deletion. If the DB still
    # exists, full tenant audit history MUST be archived successfully before the
    # database can be dropped. When the DB was manually deleted already, only
    # the surviving platform audit index can be archived; lost DB-local audit
    # data cannot be reconstructed.
    try:
        archived_count = _archive_tenant_history(db, tenant, include_tenant_database=database_was_present)
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail=(
                "Tenant deletion stopped because audit history could not be preserved. "
                "No tenant registry data was deleted."
            ),
        ) from exc

    # Remove the physical tenant database when it exists. If it was deleted
    # manually already, deprovision returns False and cleanup continues.
    try:
        database_dropped = deprovision_tenant_database(tenant["db_name"])
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f'Could not remove tenant database "{tenant["db_name"]}". Tenant was NOT deleted.',
        ) from exc

    # Finally remove the platform registry row. user_directory and the live
    # platform_audit_index cascade away; their retained audit snapshots do not,
    # because tenant_audit_archive deliberately has no FK to tenants.
    try:
        result = db.execute(text("DELETE FROM tenants WHERE id=:id"), {"id": tenant_id})
        if result.rowcount != 1:
            raise RuntimeError("Tenant registry record was not deleted")
        _archive_tenant_deleted_event(
            db, tenant, ctx.user_id, database_dropped=database_dropped,
            database_was_present=database_was_present,
        )
        db.commit()
    except Exception:
        db.rollback()
        # The physical DB may already be gone. In that case the still-visible
        # platform row will show DATABASE MISSING on the next page load, making
        # the partial state obvious and safely retryable instead of hidden.
        raise

    return {
        "id": tenant_id,
        "deleted": True,
        "db_name": tenant["db_name"],
        "database_was_present": database_was_present,
        "database_dropped": database_dropped,
        "audit_rows_archived": archived_count,
        "audit_retained": True,
    }


@router.get("/users")
def list_users(ctx: TenantContext=Depends(require_permission("platform:manage")), db: Session=Depends(get_db)):
    tenants = db.execute(text("SELECT id,name FROM tenants WHERE is_active=true ORDER BY name")).mappings().all()
    out = []
    for t in tenants:
        try:
            with tenant_session(str(t["id"])) as td:
                rows = td.execute(text("""
                    SELECT
                        u.id, u.email, u.display_name, u.is_active, u.created_at, u.last_login_at,
                        selected_role.role_id, selected_role.role_name
                    FROM users u
                    LEFT JOIN LATERAL (
                        SELECT r.id AS role_id,
                               CASE
                                   WHEN r.name LIKE :legacy_prefix THEN 'Custom Access (Legacy)'
                                   ELSE r.name
                               END AS role_name
                        FROM user_roles ur
                        JOIN roles r ON r.id=ur.role_id
                        WHERE ur.user_id=u.id
                        ORDER BY CASE WHEN r.name LIKE :legacy_prefix THEN 1 ELSE 0 END, r.created_at
                        LIMIT 1
                    ) selected_role ON true
                    ORDER BY u.display_name
                """), {"legacy_prefix": f"{LEGACY_PERSONAL_ROLE_PREFIX}%"}).mappings().all()
            out += [
                {
                    **dict(r),
                    "id": str(r["id"]),
                    "role_id": str(r["role_id"]) if r["role_id"] else None,
                    "tenant_id": str(t["id"]),
                    "tenant_name": t["name"],
                }
                for r in rows
            ]
        except Exception:
            # A tenant with a manually deleted database remains visible on the
            # Tenants page, but has no users to enumerate until cleaned up.
            continue
    return out


class NewUser(BaseModel):
    tenant_id: str
    display_name: str
    email: str
    password: Optional[str] = None
    role_id: Optional[str] = None

    @field_validator("display_name")
    @classmethod
    def validate_display_name(cls, value: str):
        value = _strip(value)
        if len(value) < 2:
            raise ValueError("Display name must be at least 2 characters")
        if len(value) > 100:
            raise ValueError("Display name must be 100 characters or fewer")
        return value

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str):
        value = _strip(value).lower()
        if len(value) > 254 or not value or "@" not in value:
            raise ValueError("Enter a valid email address")
        local, _, domain = value.rpartition("@")
        if not local or "." not in domain or domain.startswith(".") or domain.endswith("."):
            raise ValueError("Enter a valid email address")
        return value

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: Optional[str]):
        if value is None or value == "":
            return None
        if len(value) < 8:
            raise ValueError("Password must be at least 8 characters")
        if len(value) > 128:
            raise ValueError("Password must be 128 characters or fewer")
        return value


@router.post("/users")
def create_user(body: NewUser, ctx: TenantContext=Depends(require_permission("platform:manage")), db: Session=Depends(get_db)):
    tenant = _tenant_exists(db, body.tenant_id)

    # Identity routing is platform-wide. Never silently repoint an existing
    # email to another tenant (the old ON CONFLICT DO UPDATE behaviour did).
    if db.execute(text("SELECT 1 FROM user_directory WHERE lower(email)=lower(:email)"), {"email": body.email}).first():
        raise HTTPException(409, "User email already exists on this platform")

    temp = body.password or secrets.token_urlsafe(12)
    uid = None
    role_id = None
    with tenant_session(body.tenant_id) as td:
        existing = td.execute(text("SELECT id FROM users WHERE lower(email)=lower(:email)"), {"email": body.email}).first()
        if existing:
            raise HTTPException(409, "User email already exists in this tenant")

        if body.role_id:
            role = td.execute(text("""
                SELECT id,name FROM roles
                WHERE id=:role_id
                  AND name NOT LIKE :legacy_prefix
                  AND name<>:legacy_team_member
            """), {
                "role_id": body.role_id,
                "legacy_prefix": f"{LEGACY_PERSONAL_ROLE_PREFIX}%",
                "legacy_team_member": LEGACY_TEAM_MEMBER_ROLE,
            }).mappings().first()
            if not role:
                raise HTTPException(400, "Selected role does not belong to this tenant or is an internal legacy role")
            role_id = str(role["id"])
        else:
            role_id = _ensure_default_role(body.tenant_id)

        uid = td.execute(
            text("INSERT INTO users(display_name,email,password_hash) VALUES (:name,:email,:ph) RETURNING id"),
            {"name": body.display_name, "email": body.email, "ph": hash_password(temp)},
        ).scalar_one()
        td.execute(
            text("INSERT INTO user_roles(user_id,role_id) VALUES (:u,:r) ON CONFLICT DO NOTHING"),
            {"u": uid, "r": role_id},
        )
        td.commit()

    try:
        db.execute(
            text("INSERT INTO user_directory(email,tenant_id,user_id) VALUES (:e,:t,:u)"),
            {"e": body.email, "t": body.tenant_id, "u": uid},
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        # Roll back the tenant-local user as well so identity routing and tenant
        # membership can never diverge after a concurrent create.
        with tenant_session(body.tenant_id) as td:
            td.execute(text("DELETE FROM users WHERE id=:id"), {"id": uid})
            td.commit()
        raise HTTPException(409, "User email already exists on this platform") from exc

    return {
        "id": str(uid), "display_name": body.display_name, "email": body.email,
        "temporary_password": None if body.password else temp, "role_id": str(role_id),
    }


class UpdateUser(BaseModel):
    display_name: str
    email: str

    @field_validator("display_name")
    @classmethod
    def validate_display_name(cls, value: str):
        value = _strip(value)
        if len(value) < 2 or len(value) > 100:
            raise ValueError("Display name must be between 2 and 100 characters")
        return value

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str):
        value = _strip(value).lower()
        if len(value) > 254 or "@" not in value:
            raise ValueError("Enter a valid email address")
        local, _, domain = value.rpartition("@")
        if not local or "." not in domain:
            raise ValueError("Enter a valid email address")
        return value


@router.put("/users/{user_id}")
def update_user(user_id: str, body: UpdateUser, ctx: TenantContext=Depends(require_permission("platform:manage")), db: Session=Depends(get_db)):
    user, t = _find_user_tenant(db, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    conflict = db.execute(
        text("SELECT 1 FROM user_directory WHERE lower(email)=lower(:email) AND user_id<>:user_id LIMIT 1"),
        {"email": body.email, "user_id": user_id},
    ).first()
    if conflict:
        raise HTTPException(409, "User email already exists on this platform")
    with tenant_session(str(t["id"])) as td:
        td.execute(
            text("UPDATE users SET display_name=:n,email=:e WHERE id=:id"),
            {"n": body.display_name, "e": body.email, "id": user_id},
        )
        td.commit()
    db.execute(
        text("UPDATE user_directory SET email=:e WHERE tenant_id=:t AND user_id=:u"),
        {"e": body.email, "t": t["id"], "u": user_id},
    )
    db.commit()
    return {"id": user_id, "display_name": body.display_name, "email": body.email}


def _set_user_active(user_id, is_active, ctx, db):
    user, t = _find_user_tenant(db, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    if user_id == ctx.user_id and not is_active:
        raise HTTPException(400, "Cannot disable your own account")
    with tenant_session(str(t["id"])) as td:
        td.execute(text("UPDATE users SET is_active=:a WHERE id=:id"), {"a": is_active, "id": user_id})
        td.commit()
    return {"id": user_id, "is_active": is_active}


@router.put("/users/{user_id}/disable")
def disable_user(user_id, ctx=Depends(require_permission("platform:manage")), db=Depends(get_db)):
    return _set_user_active(user_id, False, ctx, db)


@router.put("/users/{user_id}/enable")
def enable_user(user_id, ctx=Depends(require_permission("platform:manage")), db=Depends(get_db)):
    return _set_user_active(user_id, True, ctx, db)


@router.delete("/users/{user_id}")
def delete_user(user_id, ctx: TenantContext=Depends(require_permission("platform:manage")), db: Session=Depends(get_db)):
    if user_id == ctx.user_id:
        raise HTTPException(400, "Cannot delete your own account")
    user, t = _find_user_tenant(db, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    with tenant_session(str(t["id"])) as td:
        td.execute(text("DELETE FROM users WHERE id=:id"), {"id": user_id})
        # Old Manage Tabs created opaque personal roles. Clean an unassigned one
        # opportunistically after its user is removed.
        td.execute(text("DELETE FROM roles WHERE name=:name AND NOT EXISTS (SELECT 1 FROM user_roles WHERE role_id=roles.id)"), {"name": f"{LEGACY_PERSONAL_ROLE_PREFIX} {user_id}"})
        td.commit()
    db.execute(text("DELETE FROM user_directory WHERE tenant_id=:t AND user_id=:u"), {"t": t["id"], "u": user_id})
    db.commit()
    return {"id": user_id, "deleted": True}


@router.post("/users/{user_id}/reset-password")
def reset_password(user_id, ctx: TenantContext=Depends(require_permission("platform:manage")), db: Session=Depends(get_db)):
    user, t = _find_user_tenant(db, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    temp = secrets.token_urlsafe(12)
    with tenant_session(str(t["id"])) as td:
        td.execute(text("UPDATE users SET password_hash=:p WHERE id=:id"), {"p": hash_password(temp), "id": user_id})
        td.commit()
    return {"id": user_id, "temporary_password": temp}


@router.get("/tenants/{tenant_id}/roles")
def list_roles(tenant_id, ctx=Depends(require_permission("platform:manage")), db=Depends(get_db)):
    tenant = _tenant_exists(db, tenant_id)
    with tenant_session(tenant_id) as td:
        rows = td.execute(text("""
            SELECT
                r.id, r.name, r.description, r.created_at, r.role_key,
                (r.role_key IS NOT NULL) AS is_system_role,
                (r.role_key=:tenant_admin_key) AS is_tenant_admin,
                COALESCE(array_agg(DISTINCT p.code) FILTER(WHERE p.code IS NOT NULL),'{}') AS permission_codes,
                COUNT(DISTINCT ur.user_id) AS user_count
            FROM roles r
            LEFT JOIN role_permissions rp ON rp.role_id=r.id
            LEFT JOIN permissions p ON p.id=rp.permission_id
            LEFT JOIN user_roles ur ON ur.role_id=r.id
            WHERE r.name NOT LIKE :legacy_prefix
              AND r.name<>:legacy_team_member
            GROUP BY r.id
            ORDER BY CASE WHEN r.role_key=:tenant_admin_key THEN 0 ELSE 1 END, r.name
        """), {
            "tenant_admin_key": TENANT_ADMIN_ROLE_KEY,
            "legacy_prefix": f"{LEGACY_PERSONAL_ROLE_PREFIX}%",
            "legacy_team_member": LEGACY_TEAM_MEMBER_ROLE,
        }).mappings().all()
    return [dict(r) for r in rows]


@router.get("/permissions")
def list_permissions(ctx=Depends(require_permission("platform:manage")), db=Depends(get_db)):
    row = db.execute(text("SELECT id,industry FROM tenants WHERE is_active=true ORDER BY created_at LIMIT 1")).mappings().first()
    if not row:
        return []
    with tenant_session(str(row["id"])) as td:
        rows = td.execute(text("SELECT id,code,description FROM permissions ORDER BY code")).mappings().all()
    return [dict(r) for r in rows]


class NewRole(BaseModel):
    name: str
    description: Optional[str] = None
    permission_codes: list[str] = []
    _strip_fields = field_validator("name")(_strip)


class UpdateRole(NewRole):
    pass


def _validate_custom_role_name(name: str) -> None:
    normalized = (name or "").strip().lower()
    if normalized == TENANT_ADMIN_ROLE_NAME.lower() or normalized == LEGACY_TEAM_MEMBER_ROLE.lower() or normalized.startswith(LEGACY_PERSONAL_ROLE_PREFIX.lower()):
        raise HTTPException(400, "That role name is reserved by Analytix")


def _validate_custom_permissions(codes: list[str]) -> None:
    try:
        validate_custom_role_permissions(codes)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _set_role_permissions(td, role_id, codes):
    _validate_custom_permissions(list(codes))
    unknown = td.execute(
        text("SELECT unnest(CAST(:codes AS text[])) EXCEPT SELECT code FROM permissions"),
        {"codes": list(codes)},
    ).scalars().all() if codes else []
    if unknown:
        raise HTTPException(400, f"Unknown permission code(s): {', '.join(map(str, unknown))}")
    td.execute(text("DELETE FROM role_permissions WHERE role_id=:r"), {"r": role_id})
    if codes:
        td.execute(
            text("INSERT INTO role_permissions(role_id,permission_id) SELECT :r,id FROM permissions WHERE code=ANY(:codes)"),
            {"r": role_id, "codes": codes},
        )


@router.post("/tenants/{tenant_id}/roles")
def create_role(tenant_id, body: NewRole, ctx=Depends(require_permission("platform:manage")), db=Depends(get_db)):
    tenant = _tenant_exists(db, tenant_id)
    _validate_custom_role_name(body.name)
    _validate_custom_permissions(body.permission_codes)
    with tenant_session(tenant_id) as td:
        try:
            rid = td.execute(
                text("INSERT INTO roles(name,description,role_key) VALUES (:n,:d,NULL) RETURNING id"),
                {"n": body.name, "d": body.description},
            ).scalar_one()
            _set_role_permissions(td, rid, body.permission_codes)
            td.commit()
        except IntegrityError as exc:
            td.rollback()
            raise HTTPException(409, "A role with this name already exists") from exc
    return {"id": str(rid), "name": body.name, "permission_codes": body.permission_codes}


def _find_role_tenant(db, role_id):
    for t in db.execute(text("SELECT id FROM tenants WHERE is_active=true")).scalars().all():
        try:
            with tenant_session(str(t)) as td:
                r = td.execute(text("SELECT id,name,role_key FROM roles WHERE id=:id"), {"id": role_id}).mappings().first()
                if r:
                    return dict(r), str(t)
        except Exception:
            continue
    return None, None


@router.put("/roles/{role_id}")
def update_role(role_id, body: UpdateRole, ctx=Depends(require_permission("platform:manage")), db=Depends(get_db)):
    row, tenant_id = _find_role_tenant(db, role_id)
    if not row:
        raise HTTPException(404, "Role not found")
    if row.get("role_key"):
        raise HTTPException(400, "Built-in domain roles are protected. Create a custom business role instead.")
    _validate_custom_role_name(body.name)
    _validate_custom_permissions(body.permission_codes)
    with tenant_session(tenant_id) as td:
        td.execute(
            text("UPDATE roles SET name=:n,description=:d WHERE id=:id"),
            {"n": body.name, "d": body.description, "id": role_id},
        )
        _set_role_permissions(td, role_id, body.permission_codes)
        td.commit()
    return {"id": role_id, "name": body.name, "permission_codes": body.permission_codes}


@router.delete("/roles/{role_id}")
def delete_role(role_id, ctx=Depends(require_permission("platform:manage")), db=Depends(get_db)):
    row, tenant_id = _find_role_tenant(db, role_id)
    if not row:
        raise HTTPException(404, "Role not found")
    if row.get("role_key"):
        raise HTTPException(400, "Built-in domain roles cannot be deleted")
    with tenant_session(tenant_id) as td:
        count = td.execute(text("SELECT COUNT(*) FROM user_roles WHERE role_id=:id"), {"id": role_id}).scalar_one()
        if count:
            raise HTTPException(409, "Role is assigned to users. Reassign them before deleting the role.")
        td.execute(text("DELETE FROM roles WHERE id=:id"), {"id": role_id})
        td.commit()
    return {"id": role_id, "deleted": True}


@router.get("/users/{user_id}/roles")
def list_user_roles(user_id, ctx=Depends(require_permission("platform:manage")), db=Depends(get_db)):
    user, t = _find_user_tenant(db, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    with tenant_session(str(t["id"])) as td:
        rows = td.execute(text("""
            SELECT r.id AS role_id,
                   CASE WHEN r.name LIKE :legacy_prefix THEN 'Custom Access (Legacy)' ELSE r.name END AS role_name,
                   r.description, r.role_key
            FROM user_roles ur
            JOIN roles r ON r.id=ur.role_id
            WHERE ur.user_id=:u
            ORDER BY CASE WHEN r.name LIKE :legacy_prefix THEN 1 ELSE 0 END, r.created_at
        """), {"u": user_id, "legacy_prefix": f"{LEGACY_PERSONAL_ROLE_PREFIX}%"}).mappings().all()
    return [dict(r) for r in rows]


class SetUserRoleInput(BaseModel):
    tenant_id: str
    role_id: str


@router.put("/users/{user_id}/role")
def set_user_role(user_id: str, body: SetUserRoleInput, ctx=Depends(require_permission("platform:manage")), db=Depends(get_db)):
    user, t = _find_user_tenant(db, user_id)
    if not user or str(t["id"]) != body.tenant_id:
        raise HTTPException(404, "User not found in tenant")
    tenant = _tenant_exists(db, body.tenant_id)
    with tenant_session(body.tenant_id) as td:
        role = td.execute(text("""
            SELECT id,name FROM roles
            WHERE id=:role_id
              AND name NOT LIKE :legacy_prefix
              AND name<>:legacy_team_member
        """), {
            "role_id": body.role_id,
            "legacy_prefix": f"{LEGACY_PERSONAL_ROLE_PREFIX}%",
            "legacy_team_member": LEGACY_TEAM_MEMBER_ROLE,
        }).mappings().first()
        if not role:
            raise HTTPException(400, "Selected role is not assignable")
        old_custom_role_ids = td.execute(text("""
            SELECT r.id FROM user_roles ur JOIN roles r ON r.id=ur.role_id
            WHERE ur.user_id=:user_id AND r.name LIKE :legacy_prefix
        """), {"user_id": user_id, "legacy_prefix": f"{LEGACY_PERSONAL_ROLE_PREFIX}%"}).scalars().all()
        td.execute(text("DELETE FROM user_roles WHERE user_id=:user_id"), {"user_id": user_id})
        td.execute(
            text("INSERT INTO user_roles(user_id,role_id) VALUES (:user_id,:role_id)"),
            {"user_id": user_id, "role_id": body.role_id},
        )
        td.execute(text("DELETE FROM user_feature_overrides WHERE user_id=:user_id"), {"user_id": user_id})
        for old_role_id in old_custom_role_ids:
            td.execute(text("DELETE FROM roles WHERE id=:id AND NOT EXISTS (SELECT 1 FROM user_roles WHERE role_id=:id)"), {"id": old_role_id})
        td.commit()
    return {"user_id": user_id, "role_id": body.role_id, "role_name": role["name"]}


class UserPermissionsInput(BaseModel):
    tenant_id: str
    permission_codes: list[str]


@router.get("/users/{user_id}/tab-access")
def get_user_tab_access(user_id: str, ctx=Depends(require_permission("platform:manage")), db=Depends(get_db)):
    user, t = _find_user_tenant(db, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    tenant = _tenant_exists(db, str(t["id"]))
    with tenant_session(str(t["id"])) as td:
        result = _user_tab_access(td, user_id)
        result["roles"] = [dict(r) for r in td.execute(text("""
            SELECT r.id, CASE WHEN r.name LIKE :legacy_prefix THEN 'Custom Access (Legacy)' ELSE r.name END AS name
            FROM user_roles ur JOIN roles r ON r.id=ur.role_id WHERE ur.user_id=:user_id
        """), {"user_id": user_id, "legacy_prefix": f"{LEGACY_PERSONAL_ROLE_PREFIX}%"}).mappings().all()]
    return result


@router.put("/users/{user_id}/permissions")
def set_user_permissions(user_id, body: UserPermissionsInput, ctx=Depends(require_permission("platform:manage")), db=Depends(get_db)):
    """Manage top-level tabs as restrictive per-user overrides.

    A checked tab must already be granted by the user's role. Manage Tabs can
    therefore REMOVE feature access but can never grant a capability the role
    does not provide, and it never creates opaque Custom — UUID roles.
    """
    user, t = _find_user_tenant(db, user_id)
    if not user or str(t["id"]) != body.tenant_id:
        raise HTTPException(404, "User not found in tenant")
    requested = set(body.permission_codes)
    unknown = sorted(requested - set(MANAGED_TAB_PERMISSIONS))
    if unknown:
        raise HTTPException(400, f"Manage Tabs cannot change these permissions: {', '.join(unknown)}")
    tenant = _tenant_exists(db, body.tenant_id)
    with tenant_session(body.tenant_id) as td:
        base = _base_user_permissions(td, user_id)
        elevation = sorted(requested - base)
        if elevation:
            raise HTTPException(
                400,
                "A tab cannot be enabled because the user's assigned role does not grant: " + ", ".join(elevation),
            )
        td.execute(
            text("DELETE FROM user_feature_overrides WHERE user_id=:user_id AND permission_code=ANY(:codes)"),
            {"user_id": user_id, "codes": list(MANAGED_TAB_PERMISSIONS)},
        )
        for code in MANAGED_TAB_PERMISSIONS:
            if code in base and code not in requested:
                td.execute(text("""
                    INSERT INTO user_feature_overrides(user_id,permission_code,enabled,updated_by,updated_at)
                    VALUES (:user_id,:code,false,:updated_by,now())
                    ON CONFLICT(user_id,permission_code)
                    DO UPDATE SET enabled=false, updated_by=EXCLUDED.updated_by, updated_at=now()
                """), {"user_id": user_id, "code": code, "updated_by": ctx.user_id})
        td.commit()
        result = _user_tab_access(td, user_id)
        result["roles"] = [dict(r) for r in td.execute(text("""
            SELECT r.id, CASE WHEN r.name LIKE :legacy_prefix THEN 'Custom Access (Legacy)' ELSE r.name END AS name
            FROM user_roles ur JOIN roles r ON r.id=ur.role_id WHERE ur.user_id=:user_id
        """), {"user_id": user_id, "legacy_prefix": f"{LEGACY_PERSONAL_ROLE_PREFIX}%"}).mappings().all()]
    return {"user_id": user_id, **result}


@router.post("/users/{user_id}/roles/{role_id}")
def assign_role(user_id, role_id, ctx=Depends(require_permission("platform:manage")), db=Depends(get_db)):
    user, t = _find_user_tenant(db, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    with tenant_session(str(t["id"])) as td:
        role = td.execute(text("SELECT id FROM roles WHERE id=:role_id AND name NOT LIKE :legacy_prefix"), {"role_id": role_id, "legacy_prefix": f"{LEGACY_PERSONAL_ROLE_PREFIX}%"}).first()
        if not role:
            raise HTTPException(400, "Selected role is not assignable")
        td.execute(text("INSERT INTO user_roles(user_id,role_id) VALUES (:u,:r) ON CONFLICT DO NOTHING"), {"u": user_id, "r": role_id})
        td.commit()
    return {"user_id": user_id, "role_id": role_id, "assigned": True}


@router.delete("/users/{user_id}/roles/{role_id}")
def remove_role(user_id, role_id, ctx=Depends(require_permission("platform:manage")), db=Depends(get_db)):
    user, t = _find_user_tenant(db, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    with tenant_session(str(t["id"])) as td:
        td.execute(text("DELETE FROM user_roles WHERE user_id=:u AND role_id=:r"), {"u": user_id, "r": role_id})
        td.commit()
    return {"user_id": user_id, "role_id": role_id, "assigned": False}


# Retain explicit tombstones so old clients fail clearly instead of writing
# customer-owned connection data through platform credentials.
@router.get("/tenants/{tenant_id}/query-parameters")
@router.put("/tenants/{tenant_id}/query-parameters")
def retired_platform_connection(tenant_id: str, ctx=Depends(require_permission("platform:manage"))):
    raise HTTPException(410, "Connection setup is owned by the customer's Tenant Admin in Data Access")

@router.delete("/query-parameters/{connection_id}")
def retired_platform_connection_delete(connection_id: str, ctx=Depends(require_permission("platform:manage"))):
    raise HTTPException(410, "Platform administrators cannot delete customer connections")

# ============================================================================
# Genie dynamic configuration — query parameters, question template,
# suggested questions (per tenant, with optional per-user override)
# ============================================================================
# This is what replaces GeniePage.tsx's old hardcoded PRODUCT_LINES /
# REGIONS / FOCUS_AREAS constants and its "claims and loss ratio"
# template — a tenant in a domain with no concept of "claims" at all
# (retail, banking, whatever) gets its OWN vocabulary here, set by a
# Platform Super Admin, never baked into the frontend.
#
# user_id is optional on every endpoint below: omit it (or pass null) to
# manage the TENANT-WIDE default; pass a specific user_id to give that
# one person their own override. GET /data/genie-config (databricks.py)
# is what an ordinary logged-in user actually sees at runtime — it tries
# their personal override first, then falls back to the tenant default.

class GenieField(BaseModel):
    field_name: str
    options: list[str]
    _strip_fields = field_validator("field_name")(_strip)


class GenieConfigInput(BaseModel):
    user_id: Optional[str] = None  # None = tenant-wide default
    fields: list[GenieField]
    template: str
    suggested_questions: list[str] = []
    _strip_fields = field_validator("template")(_strip)


@router.get("/tenants/{tenant_id}/genie-config")
def get_genie_config_admin(
    tenant_id: str,
    user_id: Optional[str] = None,
    ctx: TenantContext = Depends(require_permission("platform:manage")),
    db: Session = Depends(get_db),
):
    """Pass ?user_id=... to view a specific person's override; omit it to
    view the tenant-wide default."""
    if user_id:
        raise HTTPException(status_code=400, detail="Only tenant-wide configuration is supported here")
    tenant = get_platform_tenant(tenant_id)
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")
    with tenant_session(tenant_id) as tenant_db:
        fields = tenant_db.execute(
            text("SELECT field_name, options FROM genie_query_parameter_fields WHERE user_id IS NULL ORDER BY display_order")
        ).mappings().all()
        template_row = tenant_db.execute(
            text("SELECT template FROM genie_question_templates WHERE user_id IS NULL LIMIT 1")
        ).mappings().first()
        suggestions = tenant_db.execute(
            text("SELECT question_text FROM genie_suggested_questions WHERE user_id IS NULL ORDER BY display_order")
        ).scalars().all()
    return {
        "fields": [dict(field) for field in fields],
        "template": template_row["template"] if template_row else "",
        "suggested_questions": list(suggestions),
    }


@router.put("/tenants/{tenant_id}/genie-config")
def set_genie_config_admin(
    tenant_id: str,
    body: GenieConfigInput,
    ctx: TenantContext = Depends(require_permission("platform:manage")),
    db: Session = Depends(get_db),
):
    """
    Saves fields + template + suggested questions in one call — every
    save fully REPLACES the previous set for this exact scope
    (tenant-wide default, or one user's override), so what's shown in
    the admin UI is always exactly what gets persisted, with nothing
    left over from a previous save.
    """
    if body.user_id:
        raise HTTPException(status_code=400, detail="Only tenant-wide configuration is supported here")
    tenant = get_platform_tenant(tenant_id)
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")
    with tenant_session(tenant_id) as tenant_db:
        tenant_db.execute(text("DELETE FROM genie_query_parameter_fields WHERE user_id IS NULL"))
        tenant_db.execute(text("DELETE FROM genie_question_templates WHERE user_id IS NULL"))
        tenant_db.execute(text("DELETE FROM genie_suggested_questions WHERE user_id IS NULL"))
        for order, field in enumerate(body.fields):
            tenant_db.execute(
                text(
                    "INSERT INTO genie_query_parameter_fields "
                    "(user_id, field_name, options, display_order) "
                    "VALUES (NULL, :field_name, :options, :display_order)"
                ),
                {"field_name": field.field_name, "options": field.options, "display_order": order},
            )
        if body.template:
            tenant_db.execute(
                text("INSERT INTO genie_question_templates (user_id, template) VALUES (NULL, :template)"),
                {"template": body.template},
            )
        for order, question in enumerate(body.suggested_questions):
            tenant_db.execute(
                text(
                    "INSERT INTO genie_suggested_questions "
                    "(user_id, question_text, display_order) VALUES (NULL, :question, :display_order)"
                ),
                {"question": question, "display_order": order},
            )
        tenant_db.commit()

    return {
        "tenant_id": tenant_id, "user_id": body.user_id,
        "fields": [f.model_dump() for f in body.fields],
        "template": body.template, "suggested_questions": body.suggested_questions,
    }


# ============================================================================
# Audit Log — tenant-wise and user-wise
# ============================================================================

@router.get("/audit-log")
def get_audit_log(tenant_id:Optional[str]=None,user_id:Optional[str]=None,limit:int=200,offset:int=0,ctx=Depends(require_permission("platform:manage")),db:Session=Depends(get_db)):
    limit=max(1,min(limit,1000))
    params={"limit":limit,"offset":offset}

    # Backward-compatible until the retention migration is installed.
    if not _audit_archive_available(db):
        q="""
            SELECT pai.id,pai.tenant_id,pai.user_id,NULL::text AS user_display_name,
                   pai.action,'{}'::jsonb AS details,pai.created_at,t.name AS tenant_name,
                   false AS archived
            FROM platform_audit_index pai
            JOIN tenants t ON t.id=pai.tenant_id
            WHERE 1=1
        """
        if tenant_id:q+=" AND pai.tenant_id=:tenant_id";params["tenant_id"]=tenant_id
        if user_id:q+=" AND pai.user_id=:user_id";params["user_id"]=user_id
        q+=" ORDER BY pai.created_at DESC LIMIT :limit OFFSET :offset"
        return [dict(r) for r in db.execute(text(q),params).mappings().all()]

    q="""
        SELECT * FROM (
            SELECT
                pai.id, pai.tenant_id, pai.user_id, NULL::text AS user_display_name,
                pai.action, '{}'::jsonb AS details, pai.created_at,
                t.name AS tenant_name, false AS archived
            FROM platform_audit_index pai
            JOIN tenants t ON t.id=pai.tenant_id

            UNION ALL

            SELECT
                a.id, a.tenant_id, a.user_id, a.user_display_name_snapshot AS user_display_name,
                a.action, a.details, a.event_created_at AS created_at,
                a.tenant_name_snapshot AS tenant_name, true AS archived
            FROM tenant_audit_archive a
            WHERE NOT EXISTS (SELECT 1 FROM tenants t2 WHERE t2.id=a.tenant_id)
        ) events
        WHERE 1=1
    """
    if tenant_id:q+=" AND events.tenant_id=:tenant_id";params["tenant_id"]=tenant_id
    if user_id:q+=" AND events.user_id=:user_id";params["user_id"]=user_id
    q+=" ORDER BY events.created_at DESC LIMIT :limit OFFSET :offset"
    return [dict(r) for r in db.execute(text(q),params).mappings().all()]
