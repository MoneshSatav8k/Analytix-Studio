from __future__ import annotations

import hashlib
import json
from typing import Any
from sqlalchemy import text
from sqlalchemy.orm import Session


def query_fingerprint(public_plan: Any) -> str:
    raw = json.dumps(public_plan, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def start_analysis(
    db: Session, *, analysis_id: str, user_id: str, question: str,
    source_type: str | None = None, source_id: str | None = None,
) -> None:
    db.execute(text("""
        INSERT INTO analysis_runs(id,user_id,question,status,source_type,source_id)
        VALUES (:id,:uid,:q,'running',:source_type,:source_id)
    """), {
        "id": analysis_id, "uid": user_id, "q": question,
        "source_type": source_type, "source_id": source_id,
    })
    db.commit()


def finish_analysis(
    db: Session, *, analysis_id: str, provider: str | None,
    semantic_plan: Any = None, row_count: int | None = None,
) -> None:
    db.execute(text("""
        UPDATE analysis_runs
        SET status='completed', provider=:provider,
            semantic_plan=CAST(:plan AS jsonb),
            public_query_fingerprint=:fp,
            row_count=:row_count, finished_at=now()
        WHERE id=:id
    """), {
        "id": analysis_id,
        "provider": provider,
        "plan": json.dumps(semantic_plan) if semantic_plan is not None else None,
        "fp": query_fingerprint(semantic_plan) if semantic_plan is not None else None,
        "row_count": row_count,
    })
    db.commit()


def fail_analysis(db: Session, *, analysis_id: str, stage: str, message: str) -> None:
    db.execute(text("""
        UPDATE analysis_runs
        SET status='failed', error_stage=:stage, error_message=:message, finished_at=now()
        WHERE id=:id
    """), {"id": analysis_id, "stage": stage, "message": message[:500]})
    db.commit()


def store_steps(db: Session, analysis_id: str, stages: list[dict[str, Any]]) -> None:
    for i, stage in enumerate(stages, start=1):
        db.execute(text("""
            INSERT INTO analysis_steps(analysis_id,step_order,step_name,status,duration_ms,detail)
            VALUES (:aid,:ord,:name,:status,:duration,CAST(:detail AS jsonb))
        """), {
            "aid": analysis_id,
            "ord": i,
            "name": stage.get("name"),
            "status": stage.get("status"),
            "duration": stage.get("duration_ms"),
            "detail": json.dumps({"detail": stage.get("detail")}),
        })
    db.commit()
