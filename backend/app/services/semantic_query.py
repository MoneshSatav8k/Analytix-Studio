"""Governed semantic-query compiler.

The LLM never receives physical catalog/schema/table/column names and never
writes executable SQL. It sends a structured plan containing only opaque
semantic identifiers. This backend-only module validates that plan, resolves
opaque identifiers inside the tenant database, and builds read-only Databricks
SQL.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.data_access import (
    assert_resource_allowed,
    assert_resources_allowed,
    get_effective_row_filter,
    validate_row_filter_ast,
    DataAccessDenied,
)


class SemanticQueryError(Exception):
    pass


_ALLOWED_AGG = {"none", "count", "count_rows", "count_distinct", "sum", "avg", "min", "max"}
_ALLOWED_OPS = {"=", "!=", ">", ">=", "<", "<=", "in", "not_in", "like", "not_like", "is_null", "is_not_null"}
_SAFE_ALIAS = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")


@dataclass
class CompiledSemanticQuery:
    physical_sql: str
    public_plan: str
    output_labels: dict[str, str]


def _quote_ident(value: str) -> str:
    return "`" + str(value).replace("`", "``") + "`"


def _literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def _public_plan(plan: dict[str, Any]) -> str:
    """Safe representation suitable for logs/frontend; contains no physical names."""
    return json.dumps(plan, ensure_ascii=False, separators=(",", ":"))



def _compile_row_filter_ast(
    node: dict[str, Any],
    *,
    columns_by_id: dict[str, Any],
) -> str:
    """Compile validated structured row access rules into SQL.

    Physical field names are resolved only here in the backend.
    Raw SQL is never accepted from row_filter_json.
    """
    if "column_id" in node:
        column_id = str(node["column_id"])
        column = columns_by_id.get(column_id)
        if not column:
            raise SemanticQueryError(
                "A row access rule references a field that is no longer available."
            )

        ident = _quote_ident(column["physical_name"])
        operator = str(node["operator"]).lower()
        value = node.get("value")

        if operator == "eq":
            return f"{ident} = {_literal(value)}"
        if operator == "ne":
            return f"{ident} != {_literal(value)}"
        if operator == "gt":
            return f"{ident} > {_literal(value)}"
        if operator == "gte":
            return f"{ident} >= {_literal(value)}"
        if operator == "lt":
            return f"{ident} < {_literal(value)}"
        if operator == "lte":
            return f"{ident} <= {_literal(value)}"
        if operator == "is_null":
            return f"{ident} IS NULL"
        if operator == "is_not_null":
            return f"{ident} IS NOT NULL"
        if operator in {"in", "not_in"}:
            values = ", ".join(_literal(v) for v in value)
            keyword = "NOT IN" if operator == "not_in" else "IN"
            return f"{ident} {keyword} ({values})"

        raise SemanticQueryError("Unsupported row access operator.")

    logic = str(node["logic"]).lower()
    compiled = [
        _compile_row_filter_ast(child, columns_by_id=columns_by_id)
        for child in node["conditions"]
    ]
    joiner = " AND " if logic == "and" else " OR "
    return "(" + joiner.join(compiled) + ")"

def compile_semantic_plan(db: Session, plan: dict[str, Any], user_id: str | None = None) -> CompiledSemanticQuery:
    if not isinstance(plan, dict):
        raise SemanticQueryError("Semantic query plan must be an object.")

    from app.services.connection_policy import metadata_source_key
    source_key = metadata_source_key(db, user_id)
    table_pseudo = str(plan.get("table") or "").strip()
    if not table_pseudo:
        raise SemanticQueryError("A semantic table identifier is required.")
    source = db.execute(text("""
        SELECT id, catalog_name, schema_name
        FROM metadata_sources
        WHERE source_key=:source_key AND status='ready'
          AND EXISTS (SELECT 1 FROM metadata_tables mt
                      WHERE mt.source_id=metadata_sources.id AND mt.pseudo_name=:table_pseudo)
        ORDER BY updated_at DESC LIMIT 1
    """), {"source_key": source_key, "table_pseudo": table_pseudo}).mappings().first()
    if not source:
        raise SemanticQueryError("The selected dataset is not ready for this connection identity.")

    table = db.execute(text("""
        SELECT id, physical_name, pseudo_name, semantic_name
        FROM metadata_tables
        WHERE source_id=:sid AND pseudo_name=:pseudo
        LIMIT 1
    """), {"sid": source["id"], "pseudo": table_pseudo}).mappings().first()
    if not table:
        raise SemanticQueryError("Unknown or unauthorized semantic table identifier.")

    try:
        assert_resource_allowed(db, user_id, "table", str(table["id"]), operation="query")
    except DataAccessDenied as exc:
        raise SemanticQueryError(str(exc)) from exc

    cols = db.execute(text("""
        SELECT id, physical_name, pseudo_name, semantic_name, semantic_type, is_aggregatable
        FROM metadata_columns
        WHERE source_id=:sid AND table_id=:tid
    """), {"sid": source["id"], "tid": table["id"]}).mappings().all()
    by_pseudo = {str(c["pseudo_name"]): c for c in cols}
    by_id = {str(c["id"]): c for c in cols}

    def col(pseudo: Any):
        key = str(pseudo or "").strip()
        row = by_pseudo.get(key)
        if not row:
            raise SemanticQueryError(f"Unknown or unauthorized semantic field identifier: {key or '(empty)'}")
        try:
            assert_resource_allowed(db, user_id, "column", str(row["id"]), operation="query")
        except DataAccessDenied as exc:
            raise SemanticQueryError(str(exc)) from exc
        return row

    requested_fields = plan.get("fields") or []
    if not isinstance(requested_fields, list) or not requested_fields:
        raise SemanticQueryError("At least one semantic field is required.")
    if len(requested_fields) > 20:
        raise SemanticQueryError("Too many fields requested in one query.")

    select_parts: list[str] = []
    group_parts: list[str] = []
    output_labels: dict[str, str] = {}
    selected_aliases: set[str] = set()
    used_column_ids: set[str] = set()

    for i, item in enumerate(requested_fields, start=1):
        if not isinstance(item, dict):
            raise SemanticQueryError("Each field selection must be an object.")
        c = col(item.get("field"))
        used_column_ids.add(str(c["id"]))
        agg = str(item.get("aggregation") or "none").lower()
        if agg not in _ALLOWED_AGG:
            raise SemanticQueryError(f"Unsupported aggregation: {agg}")
        if agg in {"sum", "avg", "min", "max"} and not bool(c["is_aggregatable"]):
            raise SemanticQueryError(f"Aggregation '{agg}' is not allowed for {c['pseudo_name']}.")

        requested_alias = str(item.get("alias") or "").strip()
        alias = requested_alias if _SAFE_ALIAS.match(requested_alias) else f"result_{i}"
        if alias in selected_aliases:
            alias = f"result_{i}"
        selected_aliases.add(alias)

        expr = _quote_ident(c["physical_name"])
        if agg == "count_rows":
            expr = "COUNT(*)"
        elif agg == "count":
            expr = f"COUNT({expr})"
        elif agg == "count_distinct":
            expr = f"COUNT(DISTINCT {expr})"
        elif agg != "none":
            expr = f"{agg.upper()}({expr})"

        select_parts.append(f"{expr} AS {_quote_ident(alias)}")
        semantic_label = str(c["semantic_name"] or c["pseudo_name"])
        output_labels[alias] = "Record count" if agg == "count_rows" else (f"{agg.replace('_', ' ').title()} of {semantic_label}" if agg != "none" else semantic_label)

    explicit_group = plan.get("group_by") or []
    if not isinstance(explicit_group, list):
        raise SemanticQueryError("group_by must be a list.")
    for pseudo in explicit_group:
        c = col(pseudo)
        used_column_ids.add(str(c["id"]))
        ident = _quote_ident(c["physical_name"])
        if ident not in group_parts:
            group_parts.append(ident)

    # Non-aggregated selected fields must be grouped when any aggregate exists.
    has_agg = any(str((x or {}).get("aggregation") or "none").lower() != "none" for x in requested_fields if isinstance(x, dict))
    if has_agg:
        for item in requested_fields:
            if str(item.get("aggregation") or "none").lower() == "none":
                c = col(item.get("field"))
                used_column_ids.add(str(c["id"]))
                ident = _quote_ident(c["physical_name"])
                if ident not in group_parts:
                    group_parts.append(ident)

    where_parts: list[str] = []
    filters = plan.get("filters") or []
    if not isinstance(filters, list):
        raise SemanticQueryError("filters must be a list.")
    if len(filters) > 25:
        raise SemanticQueryError("Too many filters requested in one query.")
    for f in filters:
        if not isinstance(f, dict):
            raise SemanticQueryError("Each filter must be an object.")
        c = col(f.get("field"))
        used_column_ids.add(str(c["id"]))
        op = str(f.get("operator") or "=").lower()
        if op not in _ALLOWED_OPS:
            raise SemanticQueryError(f"Unsupported filter operator: {op}")
        ident = _quote_ident(c["physical_name"])
        value = f.get("value")
        if op == "is_null":
            where_parts.append(f"{ident} IS NULL")
        elif op == "is_not_null":
            where_parts.append(f"{ident} IS NOT NULL")
        elif op in {"in", "not_in"}:
            if not isinstance(value, list) or not value or len(value) > 100:
                raise SemanticQueryError(f"Operator {op} requires a non-empty list of at most 100 values.")
            vals = ", ".join(_literal(v) for v in value)
            where_parts.append(f"{ident} {'NOT IN' if op == 'not_in' else 'IN'} ({vals})")
        elif op in {"like", "not_like"}:
            where_parts.append(f"{ident} {'NOT LIKE' if op == 'not_like' else 'LIKE'} {_literal(value)}")
        else:
            where_parts.append(f"{ident} {op} {_literal(value)}")

    # Apply server-side row access after question filters.
    # The user's question cannot remove or weaken this predicate.
    try:
        row_filter_ast = get_effective_row_filter(
            db,
            user_id,
            str(table["id"]),
        )
        if row_filter_ast:
            validate_row_filter_ast(row_filter_ast)

            # A row rule may reference a field that is not selected by the user.
            # That is intentional: authorization predicates remain invisible to
            # the LLM/public plan while still constraining the physical query.
            row_filter_sql = _compile_row_filter_ast(
                row_filter_ast,
                columns_by_id=by_id,
            )
            where_parts.append(row_filter_sql)
    except DataAccessDenied as exc:
        raise SemanticQueryError(
            "Your row-level access rule is invalid or no longer matches the data model."
        ) from exc

    # Query permission and detailed-row permission are separate.
    #
    # Aggregate/grouped analysis can run with can_query=true.
    # A row-level/detail request (no aggregation at all) also requires
    # can_view_detail=true for the dataset and every field used.
    if not has_agg:
        try:
            assert_resource_allowed(
                db, user_id, "table", str(table["id"]), operation="detail"
            )
            assert_resources_allowed(
                db,
                user_id,
                [("column", column_id) for column_id in sorted(used_column_ids)],
                operation="detail",
            )
        except DataAccessDenied as exc:
            raise SemanticQueryError(
                "You are allowed to analyze this data, but you are not authorized "
                "to view row-level details."
            ) from exc

    catalog = _quote_ident(source["catalog_name"])
    schema = _quote_ident(source["schema_name"])
    table_name = _quote_ident(table["physical_name"])
    sql = f"SELECT {', '.join(select_parts)} FROM {catalog}.{schema}.{table_name}"
    if where_parts:
        sql += " WHERE " + " AND ".join(where_parts)
    if group_parts:
        sql += " GROUP BY " + ", ".join(group_parts)

    order_by = plan.get("order_by") or []
    if not isinstance(order_by, list):
        raise SemanticQueryError("order_by must be a list.")
    order_parts: list[str] = []
    for item in order_by[:5]:
        if not isinstance(item, dict):
            continue
        alias = str(item.get("alias") or "").strip()
        direction = str(item.get("direction") or "asc").lower()
        if alias in selected_aliases and direction in {"asc", "desc"}:
            order_parts.append(f"{_quote_ident(alias)} {direction.upper()}")
    if order_parts:
        sql += " ORDER BY " + ", ".join(order_parts)

    try:
        limit = int(plan.get("limit") or 200)
    except (TypeError, ValueError):
        limit = 200
    limit = max(1, min(limit, 500))
    sql += f" LIMIT {limit}"

    return CompiledSemanticQuery(
        physical_sql=sql,
        public_plan=_public_plan(plan),
        output_labels=output_labels,
    )
