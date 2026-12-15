from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user
from app.database import get_db
from app.services.tenant_resolver import TenantContext

router = APIRouter(prefix="/analysis", tags=["analysis"])


@router.get("/runs")
def list_runs(
    limit: int = 50,
    ctx: TenantContext = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    limit = max(1, min(limit, 200))
    rows = db.execute(text("""
        SELECT id, question, status, provider, source_type, row_count,
               started_at, finished_at, error_stage
        FROM analysis_runs
        WHERE user_id=:uid
        ORDER BY started_at DESC
        LIMIT :limit
    """), {"uid": ctx.user_id, "limit": limit}).mappings().all()
    return [dict(r) for r in rows]


@router.get("/runs/{analysis_id}")
def get_run(
    analysis_id: str,
    ctx: TenantContext = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    run = db.execute(text("""
        SELECT id, question, status, provider, source_type, semantic_plan,
               public_query_fingerprint, row_count, started_at, finished_at,
               error_stage, error_message
        FROM analysis_runs
        WHERE id=:id AND user_id=:uid
    """), {"id": analysis_id, "uid": ctx.user_id}).mappings().first()
    if not run:
        raise HTTPException(status_code=404, detail="Analysis run not found.")
    steps = db.execute(text("""
        SELECT step_order, step_name, status, duration_ms, detail
        FROM analysis_steps
        WHERE analysis_id=:id
        ORDER BY step_order
    """), {"id": analysis_id}).mappings().all()
    return {"run": dict(run), "steps": [dict(x) for x in steps]}
