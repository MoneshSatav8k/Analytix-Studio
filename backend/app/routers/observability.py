from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import get_db
from app.services.rbac import require_permission
from app.services.tenant_resolver import TenantContext

router = APIRouter(prefix="/observability", tags=["observability"])


@router.get("/summary")
def summary(
    ctx: TenantContext = Depends(require_permission("tenant:manage")),
    db: Session = Depends(get_db),
):
    rows = db.execute(text("""
        SELECT component,
               count(*) AS events,
               count(*) FILTER (WHERE status='failed') AS failures,
               round(avg(duration_ms)) AS avg_duration_ms,
               sum(COALESCE(token_input,0)) AS token_input,
               sum(COALESCE(token_output,0)) AS token_output,
               sum(COALESCE(estimated_cost,0)) AS estimated_cost
        FROM observability_events
        WHERE created_at >= now() - interval '24 hours'
        GROUP BY component
        ORDER BY component
    """)).mappings().all()
    return {"window":"24h","components":[dict(r) for r in rows]}
