from typing import Any
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.auth.dependencies import get_current_user
from app.services.investigation import contribution_analysis, trend_direction, suggest_investigations
from app.services.tenant_resolver import TenantContext

router = APIRouter(prefix="/investigation", tags=["investigation"])


class ResultPayload(BaseModel):
    columns: list[str]
    rows: list[list[Any]]
    value_index: int | None = None


@router.post("/analyze")
def analyze(body: ResultPayload, ctx: TenantContext = Depends(get_current_user)):
    value_index = body.value_index if body.value_index is not None else max(0, len(body.columns)-1)
    numeric = []
    for row in body.rows:
        try:
            numeric.append(float(row[value_index]))
        except Exception:
            pass
    return {
        "contribution": contribution_analysis(body.columns, body.rows, value_index),
        "trend": trend_direction(numeric),
        "suggestions": suggest_investigations(body.columns, body.rows),
    }
