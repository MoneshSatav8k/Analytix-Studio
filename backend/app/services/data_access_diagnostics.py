"""Strict-mode readiness and deterministic access diagnostics.

This module does not execute tenant data queries. It only validates the tenant's
authorization configuration so strict mode can be enabled with less risk.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.data_access import (
    DataAccessDenied,
    get_enforcement_mode,
    get_enforcement_mode_status,
    get_effective_row_filter,
    is_resource_allowed,
    validate_row_filter_ast,
)


def _count(db: Session, sql: str, params: dict[str, Any] | None = None) -> int:
    return int(db.execute(text(sql), params or {}).scalar() or 0)


def strict_mode_readiness(db: Session) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    active_users = _count(db, "SELECT count(*) FROM users WHERE is_active=true")
    query_role_grants = _count(
        db, "SELECT count(*) FROM role_data_access WHERE can_query=true"
    )
    query_user_allows = _count(
        db,
        """
        SELECT count(*)
        FROM user_data_access_overrides
        WHERE effect='allow' AND can_query=true
        """,
    )

    users_without_roles = _count(
        db,
        """
        SELECT count(*)
        FROM users u
        WHERE u.is_active=true
          AND NOT EXISTS (
              SELECT 1 FROM user_roles ur WHERE ur.user_id=u.id
          )
        """,
    )

    active_users_without_query_path = _count(
        db,
        """
        SELECT count(*)
        FROM users u
        WHERE u.is_active=true
          AND NOT EXISTS (
              SELECT 1
              FROM user_data_access_overrides uao
              WHERE uao.user_id=u.id
                AND uao.effect='allow'
                AND uao.can_query=true
          )
          AND NOT EXISTS (
              SELECT 1
              FROM user_roles ur
              JOIN role_data_access rda ON rda.role_id=ur.role_id
              WHERE ur.user_id=u.id
                AND rda.can_query=true
          )
        """,
    )

    invalid_row_filters = 0
    invalid_row_filter_ids: list[str] = []

    rows = db.execute(
        text(
            """
            SELECT 'role' AS rule_kind, id, table_id, row_filter_json
            FROM role_data_access
            WHERE row_filter_json IS NOT NULL
            UNION ALL
            SELECT 'user' AS rule_kind, id, table_id, row_filter_json
            FROM user_data_access_overrides
            WHERE row_filter_json IS NOT NULL
            """
        )
    ).mappings().all()

    for row in rows:
        try:
            validate_row_filter_ast(row["row_filter_json"])
            if not row["table_id"]:
                raise DataAccessDenied("Row filter is not attached to a dataset.")
            column_ids = _collect_column_ids(row["row_filter_json"])
            if not column_ids:
                raise DataAccessDenied("Row filter has no fields.")
            valid_ids = {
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
                    {
                        "table_id": str(row["table_id"]),
                        "column_ids": list(column_ids),
                    },
                ).scalars().all()
            }
            if valid_ids != column_ids:
                raise DataAccessDenied("Row filter references a missing/wrong dataset field.")
        except Exception:
            invalid_row_filters += 1
            invalid_row_filter_ids.append(str(row["id"]))

    checks.append({
        "key": "query_grants",
        "label": "At least one query access rule exists",
        "status": "pass" if (query_role_grants + query_user_allows) > 0 else "fail",
        "detail": f"{query_role_grants} role grants and {query_user_allows} user allow rules can query.",
    })
    checks.append({
        "key": "users_have_roles",
        "label": "Active users have roles",
        "status": "pass" if users_without_roles == 0 else "warning",
        "detail": f"{users_without_roles} active users currently have no role.",
    })
    checks.append({
        "key": "users_have_query_path",
        "label": "Active users have a query access path",
        "status": "pass" if active_users_without_query_path == 0 else "warning",
        "detail": f"{active_users_without_query_path} active users have no explicit query grant through role or user allow.",
    })
    checks.append({
        "key": "row_filters_valid",
        "label": "Row-level rules are valid",
        "status": "pass" if invalid_row_filters == 0 else "fail",
        "detail": (
            "All row-level rules are valid."
            if invalid_row_filters == 0
            else f"{invalid_row_filters} row-level rules are invalid or reference missing fields."
        ),
    })

    failures = sum(1 for c in checks if c["status"] == "fail")
    warnings = sum(1 for c in checks if c["status"] == "warning")
    ready = failures == 0

    return {
        "ready_for_strict": ready,
        "current_mode": get_enforcement_mode_status(db),
        "active_users": active_users,
        "checks": checks,
        "failures": failures,
        "warnings": warnings,
        "invalid_row_filter_ids": invalid_row_filter_ids,
    }


def test_access_decision(
    db: Session,
    *,
    user_id: str,
    resource_type: str,
    resource_id: str,
    operation: str,
) -> dict[str, Any]:
    allowed = is_resource_allowed(
        db,
        user_id,
        resource_type,
        resource_id,
        operation=operation,
    )

    row_filter_applied = False
    if resource_type == "table" and operation == "query":
        row_filter_applied = bool(get_effective_row_filter(db, user_id, resource_id))

    return {
        "allowed": bool(allowed),
        "operation": operation,
        "resource_type": resource_type,
        "resource_id": resource_id,
        "row_filter_applied": row_filter_applied,
        "enforcement_mode": get_enforcement_mode(db),
    }


def _collect_column_ids(node: Any) -> set[str]:
    if not isinstance(node, dict):
        return set()
    if "column_id" in node:
        value = str(node.get("column_id") or "").strip()
        return {value} if value else set()
    result: set[str] = set()
    for child in node.get("conditions") or []:
        result.update(_collect_column_ids(child))
    return result
