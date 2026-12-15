from __future__ import annotations
import json
from typing import Any
from sqlalchemy import text
from sqlalchemy.orm import Session


def emit(
    db: Session, *, analysis_id: str | None, user_id: str | None,
    component: str, event_name: str, status: str,
    duration_ms: int | None = None, provider: str | None = None,
    token_input: int | None = None, token_output: int | None = None,
    estimated_cost: float | None = None, detail: dict[str, Any] | None = None,
) -> None:
    db.execute(text("""
        INSERT INTO observability_events(
            analysis_id,user_id,component,event_name,duration_ms,status,
            provider,token_input,token_output,estimated_cost,detail
        )
        VALUES (
            :analysis_id,:user_id,:component,:event_name,:duration_ms,:status,
            :provider,:token_input,:token_output,:estimated_cost,CAST(:detail AS jsonb)
        )
    """), {
        "analysis_id": analysis_id, "user_id": user_id,
        "component": component, "event_name": event_name,
        "duration_ms": duration_ms, "status": status, "provider": provider,
        "token_input": token_input, "token_output": token_output,
        "estimated_cost": estimated_cost,
        "detail": json.dumps(detail or {}),
    })
    db.commit()
