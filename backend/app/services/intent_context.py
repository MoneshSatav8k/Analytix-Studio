"""Lightweight analytical intent extraction and follow-up context handling.

This is intentionally small and conservative: it augments the existing Genie/chat flow
without reworking the app's core design. The goal is to preserve structured state for
question understanding and follow-up questions, while keeping everything tenant-safe and
fully within the current architecture.
"""

from __future__ import annotations

import re
from typing import Any


def _normalize_metric(value: str) -> str:
    v = value.strip().lower()
    replacements = {
        "total claim amount": "claim_amount",
        "claim amount": "claim_amount",
        "total premium": "premium",
        "premium": "premium",
        "loss ratio": "loss_ratio",
        "claim count": "claim_count",
        "count": "count",
        "revenue": "revenue",
    }
    for key, mapped in replacements.items():
        if key in v:
            return mapped
    return re.sub(r"[^a-z0-9_]+", "_", v).strip("_") or "metric"


def extract_analytical_intent(question: str) -> dict[str, Any]:
    text = (question or "").strip()
    lower = text.lower()

    metric = "metric"
    aggregation = "count"
    dimensions: list[str] = []
    filters: dict[str, Any] = {}
    time_range = None
    comparison = None
    suggested_visualization = "table"
    intent = "lookup"

    if "compare" in lower or "comparison" in lower or "vs" in lower:
        intent = "comparison"
        comparison = "previous_period" if "previous" in lower or "last year" in lower or "compare it with" in lower else "same_period"
    elif "trend" in lower or "over time" in lower or "monthly" in lower or "yearly" in lower or "for the last" in lower:
        intent = "trend"
    elif "top" in lower or "bottom" in lower or "rank" in lower or "highest" in lower or "lowest" in lower:
        intent = "ranking"
    elif "percentage" in lower or "ratio" in lower or "share" in lower:
        intent = "percentage"
    elif "distribution" in lower or "by state" in lower or "by product" in lower or "by region" in lower:
        intent = "distribution"
    elif "sum" in lower or "total" in lower or "amount" in lower or "premium" in lower or "claim" in lower:
        intent = "aggregation"

    if "claim amount" in lower or "total claim" in lower:
        metric = "claim_amount"
        aggregation = "sum"
    elif "premium" in lower:
        metric = "premium"
        aggregation = "sum"
    elif "loss ratio" in lower:
        metric = "loss_ratio"
        aggregation = "avg"
    elif "count" in lower or "number of" in lower:
        metric = "count"
        aggregation = "count"

    for dim in ["state", "region", "product", "month", "year", "segment", "policy type", "customer"]:
        if dim in lower:
            dimensions.append(dim)

    if "maharashtra" in lower:
        filters["state"] = "Maharashtra"
    elif "state" in lower and "only" in lower:
        match = re.search(r"only\s+([A-Za-z ]+)", lower)
        if match:
            filters["state"] = match.group(1).strip().title()

    if "last three years" in lower or "last 3 years" in lower or "three years" in lower:
        time_range = "last_3_years"
    elif "last 12 months" in lower or "last twelve months" in lower:
        time_range = "last_12_months"
    elif "2026" in lower:
        time_range = "2026"
    elif "2025" in lower:
        time_range = "2025"
    elif "current year" in lower:
        time_range = "current_year"
    elif "previous year" in lower or "last year" in lower:
        time_range = "previous_year"

    if intent in {"comparison", "trend"}:
        suggested_visualization = "line"
    elif intent == "ranking":
        suggested_visualization = "bar"
    elif intent == "percentage":
        suggested_visualization = "donut"
    elif intent == "distribution":
        suggested_visualization = "bar"
    elif intent == "aggregation":
        suggested_visualization = "kpi"

    if "top" in lower or "highest" in lower:
        suggested_visualization = "bar"
    if "monthly" in lower or "month" in lower:
        suggested_visualization = "line"

    return {
        "intent": intent,
        "metric": metric,
        "aggregation": aggregation,
        "dimensions": dimensions,
        "filters": filters,
        "time_range": time_range,
        "comparison": comparison,
        "required_analysis": "trend_comparison" if intent in {"comparison", "trend"} else "standard_summary",
        "suggested_visualization": suggested_visualization,
        "raw_question": text,
    }


def normalize_follow_up_reference(current: dict[str, Any], user_text: str) -> dict[str, Any]:
    lower = (user_text or "").lower()
    nxt = dict(current or {})

    if any(token in lower for token in ["only", "just", "just for", "filter to", "show only"]):
        for key in ("state", "region", "product", "segment"):
            match = re.search(rf"{key}\s+(?:is\s+)?([A-Za-z][A-Za-z\s-]+)", lower)
            if match:
                nxt.setdefault("active_filters", {})[key] = match.group(1).strip().title()
                break
        if "maharashtra" in lower:
            nxt.setdefault("active_filters", {})["state"] = "Maharashtra"

    if "last year" in lower or "previous year" in lower:
        nxt["active_time_range"] = "previous_year"
    elif "current year" in lower:
        nxt["active_time_range"] = "current_year"

    if "compare" in lower and "last year" in lower:
        nxt["active_comparison"] = "previous_year"

    if "same metric" in lower or "same filter" in lower or "this" in lower:
        pass

    return nxt


def build_follow_up_context(user_text: str, previous_context: dict[str, Any] | None = None) -> dict[str, Any]:
    previous = previous_context or {}
    next_context = {
        "active_metric": previous.get("active_metric") or "claim_amount",
        "active_dimensions": list(previous.get("active_dimensions") or []),
        "active_filters": dict(previous.get("active_filters") or {}),
        "active_time_range": previous.get("active_time_range"),
        "active_comparison": previous.get("active_comparison"),
        "last_query": previous.get("last_query"),
        "last_result_schema": list(previous.get("last_result_schema") or []),
        "last_visualization": previous.get("last_visualization"),
    }

    intent = extract_analytical_intent(user_text)
    if intent.get("metric") and intent["metric"] != "metric":
        next_context["active_metric"] = intent["metric"]
    if intent.get("dimensions"):
        next_context["active_dimensions"] = intent["dimensions"]
    if intent.get("filters"):
        next_context["active_filters"].update(intent["filters"])
    if intent.get("time_range"):
        next_context["active_time_range"] = intent["time_range"]
    if intent.get("comparison"):
        next_context["active_comparison"] = intent["comparison"]

    next_context = normalize_follow_up_reference(next_context, user_text)

    # Keep only the analytical pieces relevant to the conversation. This avoids sending the
    # entire history back to the model while still preserving useful state for follow-ups.
    return next_context
