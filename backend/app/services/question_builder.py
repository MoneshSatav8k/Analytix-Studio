"""Dependent, tenant-local question builder. Browser selections are untrusted.

Only opaque IDs and authorized business labels leave this module. Aggregation
choices describe stored fields, not certified KPIs or cross-table relationships.
"""
from __future__ import annotations

from datetime import date, timedelta
from collections import Counter
import math
import re

from app.services.metadata_onboarding import authorized_metadata
from app.services.semantic_query import compile_semantic_plan
from app.services.data_access import assert_resource_allowed, DataAccessDenied
from app.guardrails.engine import PII_PATTERNS


class BuilderError(ValueError):
    pass


_SENSITIVE = re.compile(r"email|phone|mobile|address|birth|passport|aadhaar|ssn|account|customer.*name|person.*name|patient.*name|employee|beneficiary|insured.*name|gender|religion|ethnic|caste", re.I)
_NONADDITIVE = re.compile(r"ratio|rate|percent|pct|frequency|severity|average|avg|margin", re.I)


def builder_catalog(db, user_id, registry=None):
    tables, columns = registry if registry is not None else authorized_metadata(db, user_id)
    datasets = []
    for table in tables:
        fields = [c for c in columns if str(c["table_id"]) == str(table["id"])]
        if not fields:
            continue
        label = str(table["semantic_name"] or "").strip()
        if not label:
            continue
        measures = [{"id": "records", "label": "Record count", "calculations": ["count_rows"]}]
        dimensions, dates = [], []
        for field in fields:
            name = str(field["semantic_name"] or "").strip()
            if not name or _SENSITIVE.search(name):
                continue
            public = {"id": str(field["pseudo_name"]), "label": name}
            kind = str(field["semantic_type"] or "").lower()
            dtype = str(field["data_type"] or "").upper()
            if kind == "metric" and field["is_aggregatable"] and re.match(r"^(TINYINT|SMALLINT|INT|INTEGER|BIGINT|LONG|SHORT|BYTE|FLOAT|DOUBLE|DECIMAL|NUMERIC|REAL)\b", dtype):
                calculations = ["avg", "min", "max"]
                if not _NONADDITIVE.search(name):
                    calculations.insert(0, "sum")
                measures.append({**public, "calculations": calculations})
            if kind in {"dimension", "boolean"}:
                dimensions.append(public)
            if kind == "date" and ("DATE" in dtype or "TIME" in dtype):
                dates.append(public)
        datasets.append({"id": str(table["pseudo_name"]), "label": label,
                         "measures": measures, "dimensions": dimensions, "dates": dates})
    names = Counter(d["label"].casefold() for d in datasets)
    unique = [d for d in datasets if names[d["label"].casefold()] == 1]
    return {"version": 1, "datasets": unique, "omitted_ambiguous_datasets": len(datasets) - len(unique)}


def _find(items, item_id, kind):
    matches = [item for item in items if item["id"] == item_id]
    if len(matches) != 1:
        raise BuilderError(f"Select an available {kind}. Your access may have changed.")
    return matches[0]


def prepare_question(db, user_id, selection):
    if not isinstance(selection, dict):
        raise BuilderError("Select your question parameters.")
    tables, columns = authorized_metadata(db, user_id)
    dataset = _find(builder_catalog(db, user_id, (tables, columns))["datasets"], selection.get("dataset"), "dataset")
    measure = _find(dataset["measures"], selection.get("measure", "records"), "measure")
    aggregation = selection.get("calculation", "count_rows")
    if aggregation not in measure["calculations"]:
        raise BuilderError("This calculation is not supported by the selected measure.")

    # COUNT(*) still requires an authorized reference field in the compiler.
    # Match the dataset by opaque ID through its authorized parent table.
    table = _find([{"id": t["pseudo_name"], "row": t} for t in tables], dataset["id"], "dataset")["row"]
    reference = next(c for c in columns if str(c["table_id"]) == str(table["id"]))
    field = reference["pseudo_name"] if measure["id"] == "records" else measure["id"]
    plan = {"table": dataset["id"], "fields": [{"field": field, "aggregation": aggregation, "alias": "measure"}],
            "filters": [], "limit": 500}
    phrases = {"count_rows": "record count", "sum": "total", "avg": "average of stored values for", "min": "minimum", "max": "maximum"}
    metric = "record count" if measure["id"] == "records" else f"{phrases[aggregation]} {measure['label']}"
    question = f"Show {metric} in {dataset['label']}"
    base_question = question
    group_phrase = ""
    if selection.get("group_by"):
        dimension = _find(dataset["dimensions"], selection["group_by"], "breakdown")
        plan["fields"].append({"field": dimension["id"], "aggregation": "none", "alias": "breakdown"})
        group_phrase = f" by {dimension['label']}"
        question += group_phrase

    if selection.get("filter_field"):
        dimension = _find(dataset["dimensions"], selection["filter_field"], "filter")
        assert_resource_allowed(db, user_id, "table", str(table["id"]), operation="detail")
        column = next(c for c in columns if c["pseudo_name"] == dimension["id"] and str(c["table_id"]) == str(table["id"]))
        assert_resource_allowed(db, user_id, "column", str(column["id"]), operation="detail")
        value = selection.get("filter_value")
        if not isinstance(value, (str, bool, int, float)) or len(str(value)) > 200 or (isinstance(value, float) and not math.isfinite(value)):
            raise BuilderError("Choose a valid filter value.")
        if isinstance(value, str) and any(pattern.search(value) for _, pattern, _ in PII_PATTERNS):
            raise BuilderError("This filter value requires a separate sensitive-data workflow.")
        plan["filters"].append({"field": dimension["id"], "operator": "=", "value": value})
        question += f" where {dimension['label']} is {value}"

    if selection.get("date_field"):
        field = _find(dataset["dates"], selection["date_field"], "date field")
        try:
            start = date.fromisoformat(selection.get("start_date", ""))
            end = date.fromisoformat(selection.get("end_date", ""))
            until = end + timedelta(days=1)
        except (ValueError, TypeError, OverflowError):
            raise BuilderError("Choose valid start and end dates.") from None
        if start > end:
            raise BuilderError("The start date must not follow the end date.")
        plan["filters"].extend([
            {"field": field["id"], "operator": ">=", "value": start.isoformat()},
            {"field": field["id"], "operator": "<", "value": until.isoformat()},
        ])
        question += f" using {field['label']} from {start} through {end}"
    question += "."
    compile_semantic_plan(db, plan, user_id)  # Revalidate grants and row scope now.
    suffix = question[len(base_question + group_phrase):]
    alternatives = []
    if selection.get("group_by"):
        alternatives.append({"question": base_question + suffix, "selection": {**selection, "group_by": ""}})
    for dimension in dataset["dimensions"]:
        if dimension["id"] != selection.get("group_by"):
            alternatives.append({"question": base_question + f" by {dimension['label']}" + suffix,
                                 "selection": {**selection, "group_by": dimension["id"]}})
        if len(alternatives) >= 3:
            break
    return {"question": question, "plan": plan, "alternatives": alternatives}


def permitted_filter_values(db, user_id, dataset_id, field_id, client):
    tables, columns = authorized_metadata(db, user_id)
    dataset = _find(builder_catalog(db, user_id, (tables, columns))["datasets"], dataset_id, "dataset")
    dimension = _find(dataset["dimensions"], field_id, "filter")
    table = _find([{"id": t["pseudo_name"], "row": t} for t in tables], dataset_id, "dataset")["row"]
    column = next(c for c in columns if c["pseudo_name"] == field_id and str(c["table_id"]) == str(table["id"]))
    assert_resource_allowed(db, user_id, "table", str(table["id"]), operation="detail")
    assert_resource_allowed(db, user_id, "column", str(column["id"]), operation="detail")
    plan = {"table": dataset_id, "fields": [
        {"field": dimension["id"], "aggregation": "none", "alias": "filter_value"},
        {"field": dimension["id"], "aggregation": "count_rows", "alias": "row_count"}],
        "order_by": [{"alias": "filter_value", "direction": "asc"}], "limit": 51}
    compiled = compile_semantic_plan(db, plan, user_id)
    result = client.execute_sql(compiled.physical_sql)
    values = []
    for row in result.get("rows", [])[:50]:
        value = row[0] if row else None
        if value is None or len(str(value)) > 200 or (isinstance(value, float) and not math.isfinite(value)):
            continue
        if any(pattern.search(str(value)) for _, pattern, _ in PII_PATTERNS):
            continue
        if isinstance(value, (str, bool, int, float)):
            values.append(value)
    return {"values": values, "truncated": len(result.get("rows", [])) > 50}
