"""Tenant Data Access administration.

Configures Phase 7A role/user data authorization inside the CURRENT tenant DB.
No platform DB access and no domain-specific logic.
"""
from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import get_db
from app.services.audit import log_event
from app.services.rbac import require_permission
from app.services.data_access import validate_row_filter_ast, DataAccessDenied, get_enforcement_mode_status
from app.services.tenant_resolver import TenantContext
from app.services.data_access_diagnostics import strict_mode_readiness, test_access_decision

router = APIRouter(prefix="/data-access-admin", tags=["data-access-admin"])

ResourceType = Literal["all", "source", "table", "column", "metric", "dimension"]


class EnforcementIn(BaseModel):
    enforcement_mode: Literal["permissive", "strict"]


class RoleGrantIn(BaseModel):
    role_id: str
    resource_type: ResourceType
    resource_id: str | None = None
    can_query: bool = True
    can_view_detail: bool = False
    can_export: bool = False
    row_filter_json: dict[str, Any] | None = None


class AccessTestIn(BaseModel):
    user_id: str
    resource_type: ResourceType
    resource_id: str
    operation: Literal["query", "detail", "export"] = "query"


class UserOverrideIn(BaseModel):
    user_id: str
    effect: Literal["allow", "deny"]
    resource_type: ResourceType
    resource_id: str | None = None
    can_query: bool = True
    can_view_detail: bool = False
    can_export: bool = False
    row_filter_json: dict[str, Any] | None = None


def _resource_columns(resource_type: str, resource_id: str | None) -> dict:
    values = {
        "source_id": None,
        "table_id": None,
        "column_id": None,
        "metric_id": None,
        "dimension_id": None,
    }
    if resource_type == "all":
        return values
    if not resource_id:
        raise HTTPException(status_code=400, detail="Select a resource.")
    key = {
        "source": "source_id",
        "table": "table_id",
        "column": "column_id",
        "metric": "metric_id",
        "dimension": "dimension_id",
    }[resource_type]
    values[key] = resource_id
    return values


def _collect_filter_column_ids(node: Any) -> set[str]:
    if not isinstance(node, dict):
        return set()
    if "column_id" in node:
        value = str(node.get("column_id") or "").strip()
        return {value} if value else set()
    result: set[str] = set()
    for child in node.get("conditions") or []:
        result.update(_collect_filter_column_ids(child))
    return result


def _validated_row_filter(
    db: Session,
    *,
    resource_type: str,
    resource_id: str | None,
    row_filter_json: dict[str, Any] | None,
    user_effect: str | None = None,
) -> dict[str, Any] | None:
    if not row_filter_json:
        return None

    # Phase 9C deliberately supports table-scoped filters only.
    # This makes every selected field unambiguous and prevents a filter from
    # accidentally being applied to another dataset.
    if resource_type != "table" or not resource_id:
        raise HTTPException(
            status_code=400,
            detail="Row access rules can only be added to a Dataset / Table access rule.",
        )

    if user_effect == "deny":
        raise HTTPException(
            status_code=400,
            detail="Row filters are not supported on user Deny rules. Use an Allow rule for scoped row access.",
        )

    try:
        validate_row_filter_ast(row_filter_json)
    except DataAccessDenied as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    column_ids = _collect_filter_column_ids(row_filter_json)
    if not column_ids:
        raise HTTPException(status_code=400, detail="Add at least one row condition.")

    existing = {
        str(x)
        for x in db.execute(
            text(
                """
                SELECT id
                FROM metadata_columns
                WHERE table_id=:table_id
                  AND id = ANY(CAST(:column_ids AS uuid[]))
                """
            ),
            {"table_id": resource_id, "column_ids": list(column_ids)},
        ).scalars().all()
    }
    if existing != column_ids:
        raise HTTPException(
            status_code=400,
            detail="Every row-filter field must belong to the selected dataset.",
        )

    return row_filter_json


@router.get("/overview")
def overview(
    ctx: TenantContext = Depends(require_permission("data_access:manage")),
    db: Session = Depends(get_db),
):
    mode = get_enforcement_mode_status(db)

    roles = db.execute(
        text("SELECT id, name FROM roles ORDER BY name")
    ).mappings().all()

    users = db.execute(
        text("""
            SELECT id, display_name, email, is_active
            FROM users
            ORDER BY display_name, email
        """)
    ).mappings().all()

    sources = db.execute(
        text("""
            SELECT id,
                   source_key,
                   platform AS provider,
                   catalog_name,
                   schema_name,
                   status,
                   (status = 'ready') AS is_active
            FROM metadata_sources
            ORDER BY platform, catalog_name, schema_name, source_key
        """)
    ).mappings().all()

    tables = db.execute(
        text("""
            SELECT mt.id, mt.source_id, mt.semantic_name, mt.pseudo_name,
                   ms.platform AS provider, ms.catalog_name, ms.schema_name
            FROM metadata_tables mt
            JOIN metadata_sources ms ON ms.id=mt.source_id
            ORDER BY mt.semantic_name
        """)
    ).mappings().all()

    columns = db.execute(
        text("""
            SELECT mc.id, mc.table_id, mc.source_id, mc.semantic_name,
                   mc.pseudo_name, mc.data_type, mt.semantic_name AS table_name
            FROM metadata_columns mc
            JOIN metadata_tables mt ON mt.id=mc.table_id
            ORDER BY mt.semantic_name, mc.semantic_name
        """)
    ).mappings().all()

    metrics = db.execute(
        text("""
            SELECT sm.id, sm.metric_key, sm.display_name,
                   sc.display_name AS concept_name
            FROM semantic_metrics sm
            JOIN semantic_concepts sc ON sc.id=sm.concept_id
            WHERE sm.status='active' AND sc.status='active'
            ORDER BY sm.display_name
        """)
    ).mappings().all()

    dimensions = db.execute(
        text("""
            SELECT sd.id, sd.dimension_key, sd.display_name,
                   sc.display_name AS concept_name
            FROM semantic_dimensions sd
            JOIN semantic_concepts sc ON sc.id=sd.concept_id
            WHERE sd.status='active' AND sc.status='active'
            ORDER BY sd.display_name
        """)
    ).mappings().all()

    role_grants = db.execute(
        text("""
            SELECT rda.id, rda.role_id, r.name AS role_name,
                   rda.resource_type, rda.source_id, rda.table_id,
                   rda.column_id, rda.metric_id, rda.dimension_id,
                   rda.can_query, rda.can_view_detail, rda.can_export,
                   rda.row_filter_json
            FROM role_data_access rda
            JOIN roles r ON r.id=rda.role_id
            ORDER BY r.name, rda.created_at
        """)
    ).mappings().all()

    user_overrides = db.execute(
        text("""
            SELECT uao.id, uao.user_id, u.display_name, u.email,
                   uao.effect, uao.resource_type,
                   uao.source_id, uao.table_id, uao.column_id,
                   uao.metric_id, uao.dimension_id,
                   uao.can_query, uao.can_view_detail, uao.can_export,
                   uao.row_filter_json
            FROM user_data_access_overrides uao
            JOIN users u ON u.id=uao.user_id
            ORDER BY u.display_name, uao.created_at
        """)
    ).mappings().all()

    return {
        "enforcement_mode": str(mode),
        "roles": [dict(x) for x in roles],
        "users": [dict(x) for x in users],
        "resources": {
            "sources": [dict(x) for x in sources],
            "tables": [dict(x) for x in tables],
            "columns": [dict(x) for x in columns],
            "metrics": [dict(x) for x in metrics],
            "dimensions": [dict(x) for x in dimensions],
        },
        "role_grants": [dict(x) for x in role_grants],
        "user_overrides": [dict(x) for x in user_overrides],
    }



@router.get("/readiness")
def data_access_readiness(
    ctx: TenantContext = Depends(require_permission("data_access:manage")),
    db: Session = Depends(get_db),
):
    return strict_mode_readiness(db)


@router.post("/test-access")
def data_access_test(
    body: AccessTestIn,
    ctx: TenantContext = Depends(require_permission("data_access:manage")),
    db: Session = Depends(get_db),
):
    user_exists = db.execute(
        text("SELECT 1 FROM users WHERE id=:id AND is_active=true"),
        {"id": body.user_id},
    ).scalar()
    if not user_exists:
        raise HTTPException(status_code=404, detail="Active user not found.")

    return test_access_decision(
        db,
        user_id=body.user_id,
        resource_type=body.resource_type,
        resource_id=body.resource_id,
        operation=body.operation,
    )


@router.put("/enforcement")
def set_enforcement(
    body: EnforcementIn,
    ctx: TenantContext = Depends(require_permission("data_access:manage")),
    db: Session = Depends(get_db),
):
    if body.enforcement_mode == "strict":
        readiness = strict_mode_readiness(db)
        if not readiness["ready_for_strict"]:
            failed = [c["label"] for c in readiness["checks"] if c["status"] == "fail"]
            raise HTTPException(
                status_code=400,
                detail="Strict mode is blocked until these checks pass: " + "; ".join(failed),
            )

    db.execute(
        text("""
            INSERT INTO data_access_settings(id, enforcement_mode, updated_at)
            VALUES (1, :mode, now())
            ON CONFLICT (id)
            DO UPDATE SET enforcement_mode=EXCLUDED.enforcement_mode, updated_at=now()
        """),
        {"mode": body.enforcement_mode},
    )
    db.commit()
    log_event(
        db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        action="data_access.enforcement_changed",
        details={"mode": body.enforcement_mode},
    )
    return {"status": "ok", "enforcement_mode": body.enforcement_mode}


@router.post("/role-grants")
def add_role_grant(
    body: RoleGrantIn,
    ctx: TenantContext = Depends(require_permission("data_access:manage")),
    db: Session = Depends(get_db),
):
    role_exists = db.execute(
        text("SELECT 1 FROM roles WHERE id=:id"), {"id": body.role_id}
    ).scalar()
    if not role_exists:
        raise HTTPException(status_code=404, detail="Role not found.")

    # A schema is represented by a metadata_source row. Do not allow a role
    # to be assigned a different user's personal connection or an unready scan.
    if body.resource_type == "source":
        ready = db.execute(text("""SELECT 1 FROM metadata_sources
            WHERE id=:sid AND source_key='shared' AND status='ready'"""),
            {"sid": body.resource_id}).scalar()
        if not ready:
            raise HTTPException(status_code=400, detail="Select a ready schema onboarded by the tenant administrator.")
    cols = _resource_columns(body.resource_type, body.resource_id)
    row_filter = _validated_row_filter(
        db,
        resource_type=body.resource_type,
        resource_id=body.resource_id,
        row_filter_json=body.row_filter_json,
    )
    grant_id = db.execute(
        text("""
            INSERT INTO role_data_access(
                role_id, resource_type,
                source_id, table_id, column_id, metric_id, dimension_id,
                can_query, can_view_detail, can_export, row_filter_json
            )
            VALUES (
                :role_id, :resource_type,
                :source_id, :table_id, :column_id, :metric_id, :dimension_id,
                :can_query, :can_view_detail, :can_export,
                CAST(:row_filter_json AS jsonb)
            )
            RETURNING id
        """),
        {
            "role_id": body.role_id,
            "resource_type": body.resource_type,
            **cols,
            "can_query": body.can_query,
            "can_view_detail": body.can_view_detail,
            "can_export": body.can_export,
            "row_filter_json": json.dumps(row_filter) if row_filter else None,
        },
    ).scalar()
    db.commit()
    log_event(
        db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        action="data_access.role_grant_added",
        details={
            "role_id": body.role_id,
            "resource_type": body.resource_type,
            "has_row_filter": bool(row_filter),
        },
    )
    return {"status": "ok", "id": str(grant_id)}


@router.delete("/role-grants/{grant_id}")
def delete_role_grant(
    grant_id: str,
    ctx: TenantContext = Depends(require_permission("data_access:manage")),
    db: Session = Depends(get_db),
):
    deleted = db.execute(
        text("DELETE FROM role_data_access WHERE id=:id RETURNING id"),
        {"id": grant_id},
    ).scalar()
    if not deleted:
        raise HTTPException(status_code=404, detail="Access grant not found.")
    db.commit()
    log_event(
        db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        action="data_access.role_grant_deleted",
        details={"grant_id": grant_id},
    )
    return {"status": "ok"}


@router.post("/user-overrides")
def add_user_override(
    body: UserOverrideIn,
    ctx: TenantContext = Depends(require_permission("data_access:manage")),
    db: Session = Depends(get_db),
):
    user_exists = db.execute(
        text("SELECT 1 FROM users WHERE id=:id"), {"id": body.user_id}
    ).scalar()
    if not user_exists:
        raise HTTPException(status_code=404, detail="User not found.")

    cols = _resource_columns(body.resource_type, body.resource_id)
    row_filter = _validated_row_filter(
        db,
        resource_type=body.resource_type,
        resource_id=body.resource_id,
        row_filter_json=body.row_filter_json,
        user_effect=body.effect,
    )
    override_id = db.execute(
        text("""
            INSERT INTO user_data_access_overrides(
                user_id, effect, resource_type,
                source_id, table_id, column_id, metric_id, dimension_id,
                can_query, can_view_detail, can_export, row_filter_json
            )
            VALUES (
                :user_id, :effect, :resource_type,
                :source_id, :table_id, :column_id, :metric_id, :dimension_id,
                :can_query, :can_view_detail, :can_export,
                CAST(:row_filter_json AS jsonb)
            )
            RETURNING id
        """),
        {
            "user_id": body.user_id,
            "effect": body.effect,
            "resource_type": body.resource_type,
            **cols,
            "can_query": body.can_query,
            "can_view_detail": body.can_view_detail,
            "can_export": body.can_export,
            "row_filter_json": json.dumps(row_filter) if row_filter else None,
        },
    ).scalar()
    db.commit()
    log_event(
        db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        action="data_access.user_override_added",
        details={
            "target_user_id": body.user_id,
            "effect": body.effect,
            "resource_type": body.resource_type,
            "has_row_filter": bool(row_filter),
        },
    )
    return {"status": "ok", "id": str(override_id)}


@router.delete("/user-overrides/{override_id}")
def delete_user_override(
    override_id: str,
    ctx: TenantContext = Depends(require_permission("data_access:manage")),
    db: Session = Depends(get_db),
):
    deleted = db.execute(
        text("DELETE FROM user_data_access_overrides WHERE id=:id RETURNING id"),
        {"id": override_id},
    ).scalar()
    if not deleted:
        raise HTTPException(status_code=404, detail="User override not found.")
    db.commit()
    log_event(
        db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        action="data_access.user_override_deleted",
        details={"override_id": override_id},
    )
    return {"status": "ok"}
