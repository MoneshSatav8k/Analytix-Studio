from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.services.rbac import require_permission
from app.services.tenant_resolver import TenantContext
from app.services.audit import log_event
from app.services.semantic_compatibility_auto import (
    rebuild_auto_compatibility,
    list_metric_dimension_matches,
)
from app.services.semantic_schema_learning import semantic_schema_health
from app.services.kpi_discovery import (
    discover_kpi_suggestions,
    list_kpi_suggestions,
    approve_kpi_suggestion,
    reject_kpi_suggestion,
)
from app.services.semantic_learning import (
    scan_metadata_suggestions,
    list_learning_overview,
    approve_suggestion,
    reject_suggestion,
    set_learning_status,
    correct_learned_term,
    bulk_approve_clear_suggestions,
)

router = APIRouter(prefix="/semantic-learning", tags=["semantic-learning"])


@router.get("/overview")
def overview(
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
    db: Session = Depends(get_db),
):
    return list_learning_overview(db)


@router.post("/scan")
def scan(
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
    db: Session = Depends(get_db),
):
    result = scan_metadata_suggestions(db, approved_by=ctx.user_id)
    log_event(
        db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        action="semantic.auto_scan",
        details=result,
    )
    try:
        result["compatibility"] = rebuild_auto_compatibility(db)
    except Exception:
        result["compatibility"] = {"status": "skipped"}
    return result


@router.post("/suggestions/approve-clear")
def approve_clear(
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
    db: Session = Depends(get_db),
):
    result = bulk_approve_clear_suggestions(db, approved_by=ctx.user_id)
    try:
        compatibility = rebuild_auto_compatibility(db)
    except Exception:
        compatibility = {"status": "skipped"}
    log_event(
        db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        action="semantic.clear_suggestions_bulk_approved",
        details={**result, "compatibility": compatibility},
    )
    return {**result, "compatibility": compatibility}


@router.post("/suggestions/{suggestion_id}/approve")
def approve(
    suggestion_id: str,
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
    db: Session = Depends(get_db),
):
    try:
        result = approve_suggestion(db, suggestion_id, approved_by=ctx.user_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    try:
        result["compatibility"] = rebuild_auto_compatibility(db)
    except Exception:
        result["compatibility"] = {"status": "skipped"}

    log_event(
        db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        action="semantic.suggestion_approved",
        details={"suggestion_id": suggestion_id, **result},
    )
    return result


@router.post("/suggestions/{suggestion_id}/reject")
def reject(
    suggestion_id: str,
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
    db: Session = Depends(get_db),
):
    reject_suggestion(db, suggestion_id)
    log_event(
        db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        action="semantic.suggestion_rejected",
        details={"suggestion_id": suggestion_id},
    )
    return {"status": "ok"}


@router.post("/matches/refresh")
def refresh_matches(
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
    db: Session = Depends(get_db),
):
    result = rebuild_auto_compatibility(db)
    log_event(
        db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        action="semantic.compatibility_refreshed",
        details=result,
    )
    return result


@router.get("/matches")
def get_matches(
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
    db: Session = Depends(get_db),
):
    return {"matches": list_metric_dimension_matches(db)}


@router.post("/kpis/discover")
def discover_kpis(
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
    db: Session = Depends(get_db),
):
    result = discover_kpi_suggestions(db)
    log_event(
        db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        action="semantic.kpi_discovery",
        details=result,
    )
    return result


@router.get("/kpis")
def get_kpis(
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
    db: Session = Depends(get_db),
):
    return {"suggestions": list_kpi_suggestions(db)}


@router.post("/kpis/{suggestion_id}/approve")
def approve_kpi(
    suggestion_id: str,
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
    db: Session = Depends(get_db),
):
    try:
        result = approve_kpi_suggestion(db, suggestion_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    # A new calculated metric may now have valid groups.
    try:
        result["compatibility"] = rebuild_auto_compatibility(db)
    except Exception:
        result["compatibility"] = {"status": "skipped"}

    log_event(
        db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        action="semantic.kpi_approved",
        details={"suggestion_id": suggestion_id, **result},
    )
    return result


@router.post("/kpis/{suggestion_id}/reject")
def reject_kpi(
    suggestion_id: str,
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
    db: Session = Depends(get_db),
):
    try:
        reject_kpi_suggestion(db, suggestion_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {"status": "ok"}


@router.get("/schema-health")
def get_schema_health(
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
    db: Session = Depends(get_db),
):
    return semantic_schema_health(db)


class DictionaryCorrectionRequest(BaseModel):
    concept_id: str


@router.post("/dictionary/{learning_id}/correct")
def correct_dictionary(
    learning_id: str,
    body: DictionaryCorrectionRequest,
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
    db: Session = Depends(get_db),
):
    try:
        result = correct_learned_term(db, learning_id, body.concept_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    log_event(
        db,
        tenant_id=ctx.tenant_id,
        user_id=ctx.user_id,
        action="semantic.learned_term_corrected",
        details={
            "learning_id": learning_id,
            "concept_id": body.concept_id,
            "term": result.get("term"),
            "display_name": result.get("display_name"),
        },
    )
    return result


@router.post("/dictionary/{learning_id}/approve")
def approve_dictionary(
    learning_id: str,
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
    db: Session = Depends(get_db),
):
    try:
        set_learning_status(db, learning_id, "approved")
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {"status": "ok"}


@router.post("/dictionary/{learning_id}/reject")
def reject_dictionary(
    learning_id: str,
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
    db: Session = Depends(get_db),
):
    try:
        set_learning_status(db, learning_id, "rejected")
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {"status": "ok"}
