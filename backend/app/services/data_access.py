"""Source-agnostic tenant role/user data authorization.

Order:
1. Explicit user DENY
2. Explicit user ALLOW
3. Role grant
4. Tenant enforcement mode default

Parent inheritance:
all -> everything
source -> tables and columns in that source
table -> columns in that table
metric/dimension/column -> exact resource

row_filter_json is reserved for a later safe filter-AST compiler. Raw SQL
predicates must never be stored there.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session


class DataAccessDenied(Exception):
    pass


class AccessPolicyUnavailable(HTTPException):
    """Stop an authorization decision when its tenant policy cannot be verified."""

    def __init__(self) -> None:
        super().__init__(
            status_code=503,
            detail="Data access settings are unavailable. Contact your Tenant Admin.",
        )


@dataclass(frozen=True)
class ResourceRef:
    resource_type: str
    source_id: str | None = None
    table_id: str | None = None
    column_id: str | None = None
    metric_id: str | None = None
    dimension_id: str | None = None


def get_enforcement_mode_status(db: Session) -> str:
    """Return a status for administration; never treat unknown as permissive.

    A missing or invalid row can be repaired through the administration API.
    A database error must stop the request because the database itself may be
    unavailable or its transaction may no longer be usable.
    """
    try:
        mode = db.execute(
            text("SELECT enforcement_mode FROM data_access_settings WHERE id=1")
        ).scalar()
    except Exception as exc:
        raise AccessPolicyUnavailable() from exc
    normalized = mode.strip().lower() if isinstance(mode, str) else ""
    return normalized if normalized in {"strict", "permissive"} else "unavailable"


def get_enforcement_mode(db: Session) -> str:
    mode = get_enforcement_mode_status(db)
    if mode == "unavailable":
        raise AccessPolicyUnavailable()
    return mode


def _has_permission(db: Session, user_id: str, code: str) -> bool:
    # Keep this helper fail-closed for non-session/dummy objects used by the
    # pure policy tests. Real request paths always pass a SQLAlchemy Session.
    if not hasattr(db, "execute"):
        return False
    return db.execute(
        text(
            "SELECT 1 FROM user_roles ur "
            "JOIN role_permissions rp ON rp.role_id=ur.role_id "
            "JOIN permissions p ON p.id=rp.permission_id "
            "WHERE ur.user_id=:user_id AND p.code=:code LIMIT 1"
        ),
        {"user_id": user_id, "code": code},
    ).first() is not None


def _role_ids(db: Session, user_id: str) -> list[str]:
    return [
        str(x)
        for x in db.execute(
            text("SELECT role_id FROM user_roles WHERE user_id=:uid"),
            {"uid": user_id},
        ).scalars().all()
    ]


def _resource_lineage(db: Session, resource_type: str, resource_id: str) -> ResourceRef:
    if resource_type == "source":
        return ResourceRef("source", source_id=str(resource_id))

    if resource_type == "table":
        r = db.execute(
            text("SELECT id, source_id FROM metadata_tables WHERE id=:id"),
            {"id": resource_id},
        ).mappings().first()
        if not r:
            raise DataAccessDenied("Unknown dataset resource.")
        return ResourceRef("table", source_id=str(r["source_id"]), table_id=str(r["id"]))

    if resource_type == "column":
        r = db.execute(
            text("SELECT id, source_id, table_id FROM metadata_columns WHERE id=:id"),
            {"id": resource_id},
        ).mappings().first()
        if not r:
            raise DataAccessDenied("Unknown field resource.")
        return ResourceRef(
            "column",
            source_id=str(r["source_id"]),
            table_id=str(r["table_id"]),
            column_id=str(r["id"]),
        )

    if resource_type == "metric":
        return ResourceRef("metric", metric_id=str(resource_id))
    if resource_type == "dimension":
        return ResourceRef("dimension", dimension_id=str(resource_id))
    raise DataAccessDenied(f"Unsupported resource type: {resource_type}")


def _matches(rule: dict[str, Any], ref: ResourceRef) -> bool:
    rt = str(rule.get("resource_type") or "")
    if rt == "all":
        return True
    if rt == "source":
        return bool(ref.source_id and str(rule.get("source_id")) == ref.source_id)
    if rt == "table":
        return bool(ref.table_id and str(rule.get("table_id")) == ref.table_id)
    if rt == "column":
        return bool(ref.column_id and str(rule.get("column_id")) == ref.column_id)
    if rt == "metric":
        return bool(ref.metric_id and str(rule.get("metric_id")) == ref.metric_id)
    if rt == "dimension":
        return bool(ref.dimension_id and str(rule.get("dimension_id")) == ref.dimension_id)
    return False


def _role_rules(db: Session, user_id: str) -> list[dict[str, Any]]:
    role_ids = _role_ids(db, user_id)
    if not role_ids:
        return []
    rows = db.execute(
        text("""
            SELECT resource_type, source_id, table_id, column_id,
                   metric_id, dimension_id, can_query, can_view_detail,
                   can_export, row_filter_json
            FROM role_data_access
            WHERE role_id = ANY(CAST(:role_ids AS uuid[]))
        """),
        {"role_ids": role_ids},
    ).mappings().all()
    return [dict(r) for r in rows]


def _user_rules(db: Session, user_id: str) -> list[dict[str, Any]]:
    rows = db.execute(
        text("""
            SELECT effect, resource_type, source_id, table_id, column_id,
                   metric_id, dimension_id, can_query, can_view_detail,
                   can_export, row_filter_json
            FROM user_data_access_overrides
            WHERE user_id=:uid
        """),
        {"uid": user_id},
    ).mappings().all()
    return [dict(r) for r in rows]


def is_resource_allowed(
    db: Session,
    user_id: str | None,
    resource_type: str,
    resource_id: str,
    *,
    operation: str = "query",
) -> bool:
    mode = get_enforcement_mode(db)
    if not user_id:
        return mode == "permissive"

    # Tenant Admin receives administrative visibility across every onboarded
    # schema/table for its OWN physical tenant database. This is intentionally
    # separate from platform administration and never crosses tenant databases.
    if _has_permission(db, user_id, "schema:read_all"):
        return True

    permission_col = {
        "query": "can_query",
        "detail": "can_view_detail",
        "export": "can_export",
    }.get(operation)
    if not permission_col:
        raise ValueError(f"Unsupported operation: {operation}")

    ref = _resource_lineage(db, resource_type, resource_id)
    user_rules = _user_rules(db, user_id)

    for rule in user_rules:
        if rule.get("effect") == "deny" and _matches(rule, ref) and bool(rule.get(permission_col)):
            return False

    for rule in user_rules:
        if rule.get("effect") == "allow" and _matches(rule, ref) and bool(rule.get(permission_col)):
            return True

    for rule in _role_rules(db, user_id):
        if _matches(rule, ref) and bool(rule.get(permission_col)):
            return True

    return mode == "permissive"


def assert_resource_allowed(
    db: Session,
    user_id: str | None,
    resource_type: str,
    resource_id: str,
    *,
    operation: str = "query",
) -> None:
    if not is_resource_allowed(db, user_id, resource_type, resource_id, operation=operation):
        raise DataAccessDenied(f"You are not authorized to {operation} this {resource_type}.")


def filter_metadata_for_user(
    db: Session,
    user_id: str | None,
    source_id: str,
    tables: list[dict[str, Any]],
    columns: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    allowed_tables = [
        t for t in tables
        if is_resource_allowed(db, user_id, "table", str(t["id"]))
    ]
    allowed_table_ids = {str(t["id"]) for t in allowed_tables}

    allowed_columns = [
        c for c in columns
        if str(c["table_id"]) in allowed_table_ids
        and is_resource_allowed(db, user_id, "column", str(c["id"]))
    ]

    tables_with_fields = {str(c["table_id"]) for c in allowed_columns}
    allowed_tables = [t for t in allowed_tables if str(t["id"]) in tables_with_fields]
    valid_table_ids = {str(t["id"]) for t in allowed_tables}
    allowed_columns = [c for c in allowed_columns if str(c["table_id"]) in valid_table_ids]

    return allowed_tables, allowed_columns


def is_concept_allowed(
    db: Session,
    user_id: str | None,
    concept_id: str,
    concept_type: str,
) -> bool:
    mode = get_enforcement_mode(db)
    if concept_type == "metric":
        ids = db.execute(
            text("SELECT id FROM semantic_metrics WHERE concept_id=:cid AND status='active'"),
            {"cid": concept_id},
        ).scalars().all()
        if ids:
            return any(is_resource_allowed(db, user_id, "metric", str(x)) for x in ids)

    if concept_type == "dimension":
        ids = db.execute(
            text("SELECT id FROM semantic_dimensions WHERE concept_id=:cid AND status='active'"),
            {"cid": concept_id},
        ).scalars().all()
        if ids:
            return any(is_resource_allowed(db, user_id, "dimension", str(x)) for x in ids)

    bindings = db.execute(
        text("""
            SELECT metadata_table_id, metadata_column_id
            FROM semantic_bindings
            WHERE concept_id=:cid AND approved=true
        """),
        {"cid": concept_id},
    ).mappings().all()

    if bindings:
        for b in bindings:
            if b["metadata_column_id"] and is_resource_allowed(
                db, user_id, "column", str(b["metadata_column_id"])
            ):
                return True
            if b["metadata_table_id"] and is_resource_allowed(
                db, user_id, "table", str(b["metadata_table_id"])
            ):
                return True
        return False

    return mode == "permissive"


def has_any_query_access(db: Session, user_id: str | None) -> bool:
    if get_enforcement_mode(db) == "permissive":
        return True
    if not user_id:
        return False
    if _has_permission(db, user_id, "schema:read_all"):
        return True

    if db.execute(
        text("""
            SELECT 1 FROM user_data_access_overrides
            WHERE user_id=:uid AND effect='allow' AND can_query=true
            LIMIT 1
        """),
        {"uid": user_id},
    ).scalar():
        return True

    return bool(
        db.execute(
            text("""
                SELECT 1
                FROM role_data_access rda
                JOIN user_roles ur ON ur.role_id=rda.role_id
                WHERE ur.user_id=:uid AND rda.can_query=true
                LIMIT 1
            """),
            {"uid": user_id},
        ).scalar()
    )



_ALLOWED_ROW_FILTER_OPERATORS = {
    "eq", "ne", "gt", "gte", "lt", "lte",
    "in", "not_in", "is_null", "is_not_null",
}
_ALLOWED_ROW_FILTER_LOGIC = {"and", "or"}
_MAX_ROW_FILTER_DEPTH = 4
_MAX_ROW_FILTER_CONDITIONS = 25
_MAX_ROW_FILTER_LIST_VALUES = 100


def _matching_query_rules(
    db: Session,
    user_id: str | None,
    resource_type: str,
    resource_id: str,
) -> list[dict[str, Any]]:
    """Return the grants that actually authorize query access to this resource.

    Explicit user ALLOW rules take precedence over role grants.
    Explicit user DENY is handled by is_resource_allowed() before this helper is used.
    """
    if not user_id:
        return []

    ref = _resource_lineage(db, resource_type, resource_id)
    user_rules = _user_rules(db, user_id)

    explicit_allows = [
        rule
        for rule in user_rules
        if rule.get("effect") == "allow"
        and _matches(rule, ref)
        and bool(rule.get("can_query"))
    ]
    if explicit_allows:
        return explicit_allows

    return [
        rule
        for rule in _role_rules(db, user_id)
        if _matches(rule, ref) and bool(rule.get("can_query"))
    ]


def get_effective_row_filter(
    db: Session,
    user_id: str | None,
    table_id: str,
) -> dict[str, Any] | None:
    """Resolve the effective structured row filter for one dataset.

    Multiple grants are an authorization UNION, so their row scopes are OR'ed.
    If any matching grant is unfiltered, that grant permits all rows and no row
    filter is required.

    Example stored JSON:
    {
      "logic": "and",
      "conditions": [
        {"column_id": "<uuid>", "operator": "eq", "value": "West"}
      ]
    }

    No SQL text is accepted here.
    """
    if not user_id:
        return None
    if _has_permission(db, user_id, "schema:read_all"):
        # Tenant Admin has tenant-wide administrative visibility and is not
        # constrained by per-role row scopes inside its own tenant database.
        return None

    # Full resource authorization is checked separately by the query compiler.
    rules = _matching_query_rules(db, user_id, "table", str(table_id))
    if not rules:
        return None

    filters: list[dict[str, Any]] = []
    for rule in rules:
        raw = rule.get("row_filter_json")
        if raw in (None, {}, []):
            # One matching unfiltered grant allows all rows.
            return None
        if not isinstance(raw, dict):
            raise DataAccessDenied("Invalid row access rule configuration.")
        filters.append(raw)

    if not filters:
        return None
    if len(filters) == 1:
        return filters[0]

    return {"logic": "or", "conditions": filters}


def validate_row_filter_ast(
    node: Any,
    *,
    depth: int = 0,
    counter: list[int] | None = None,
) -> None:
    """Validate row_filter_json as data, never executable SQL."""
    if counter is None:
        counter = [0]

    if depth > _MAX_ROW_FILTER_DEPTH:
        raise DataAccessDenied("Row access rule is too deeply nested.")
    if not isinstance(node, dict):
        raise DataAccessDenied("Invalid row access rule.")

    # Leaf condition
    if "column_id" in node:
        allowed_keys = {"column_id", "operator", "value"}
        if set(node.keys()) - allowed_keys:
            raise DataAccessDenied("Unsupported field in row access rule.")

        column_id = str(node.get("column_id") or "").strip()
        operator = str(node.get("operator") or "").lower().strip()
        if not column_id:
            raise DataAccessDenied("Row access rule is missing a field.")
        if operator not in _ALLOWED_ROW_FILTER_OPERATORS:
            raise DataAccessDenied("Unsupported row access operator.")

        counter[0] += 1
        if counter[0] > _MAX_ROW_FILTER_CONDITIONS:
            raise DataAccessDenied("Too many row access conditions.")

        value = node.get("value")
        if operator in {"is_null", "is_not_null"}:
            return
        if operator in {"in", "not_in"}:
            if not isinstance(value, list) or not value:
                raise DataAccessDenied("Row access list cannot be empty.")
            if len(value) > _MAX_ROW_FILTER_LIST_VALUES:
                raise DataAccessDenied("Too many values in row access rule.")
        return

    # Group node
    allowed_keys = {"logic", "conditions"}
    if set(node.keys()) - allowed_keys:
        raise DataAccessDenied("Unsupported field in row access rule.")

    logic = str(node.get("logic") or "").lower().strip()
    conditions = node.get("conditions")
    if logic not in _ALLOWED_ROW_FILTER_LOGIC:
        raise DataAccessDenied("Unsupported row access logic.")
    if not isinstance(conditions, list) or not conditions:
        raise DataAccessDenied("Row access rule group cannot be empty.")
    if len(conditions) > _MAX_ROW_FILTER_CONDITIONS:
        raise DataAccessDenied("Too many row access conditions.")

    for child in conditions:
        validate_row_filter_ast(child, depth=depth + 1, counter=counter)

def assert_resources_allowed(
    db: Session,
    user_id: str | None,
    resources: list[tuple[str, str]],
    *,
    operation: str = "query",
) -> None:
    """Fail closed if any requested resource is not allowed for the operation."""
    seen: set[tuple[str, str]] = set()
    for resource_type, resource_id in resources:
        key = (str(resource_type), str(resource_id))
        if key in seen:
            continue
        seen.add(key)
        assert_resource_allowed(
            db,
            user_id,
            str(resource_type),
            str(resource_id),
            operation=operation,
        )
