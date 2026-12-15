from __future__ import annotations
import json
from typing import Any
from sqlalchemy import text
from sqlalchemy.orm import Session


class SecurityPolicyViolation(Exception):
    pass


def enforce_result_limits(rows: list[list[Any]], *, max_rows: int = 500) -> list[list[Any]]:
    if len(rows) > max_rows:
        return rows[:max_rows]
    return rows


def enforce_minimum_group_size(rows: list[list[Any]], count_index: int | None, minimum: int = 5) -> list[list[Any]]:
    if count_index is None:
        return rows
    filtered = []
    for row in rows:
        try:
            if int(row[count_index]) >= minimum:
                filtered.append(row)
        except Exception:
            continue
    return filtered


def record_security_event(
    db: Session, *, user_id: str | None, event_type: str,
    severity: str, analysis_id: str | None, detail: dict[str, Any],
) -> None:
    db.execute(text("""
        INSERT INTO security_events(user_id,event_type,severity,analysis_id,detail)
        VALUES (:uid,:type,:severity,:aid,CAST(:detail AS jsonb))
    """), {
        "uid": user_id, "type": event_type, "severity": severity,
        "aid": analysis_id, "detail": json.dumps(detail),
    })
    db.commit()


def reject_excessive_extraction(limit: int, *, maximum: int = 500) -> None:
    if limit > maximum:
        raise SecurityPolicyViolation(
            f"Requested row limit {limit} exceeds the governed maximum of {maximum}."
        )
