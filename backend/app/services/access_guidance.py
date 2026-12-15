"""Member guidance built from the same authorized metadata as Ask AI.

Legacy free-text tenant templates have no resource/value bindings, so they
cannot be safely filtered. Do not return them as governed recommendations.
No row values, physical names, external LLM or live data queries are used here.
"""
from __future__ import annotations

import re
from collections import Counter

from app.services.metadata_onboarding import build_semantic_context, MetadataOnboardingError
from app.services.prompt_intelligence import _safe_dimensions


def guidance_from_context(context: str) -> dict:
    datasets: list[dict] = []
    current = None
    for line in context.splitlines():
        dataset = re.match(r"\s*- DATASET\s+tbl_[A-Za-z0-9]+\s+—\s+(.+)$", line)
        field = re.match(r"\s*- FIELD\s+fld_[A-Za-z0-9]+\s+—\s+(.+?)\s+\(([^)]+)\)", line)
        if dataset:
            current = {"label": dataset.group(1).strip(), "fields": []}
            datasets.append(current)
        elif field and current is not None:
            current["fields"].append({"label": field.group(1).strip(), "type": field.group(2)})

    # Ambiguous labels must not select an arbitrary underlying dataset.
    counts = Counter(d["label"].casefold() for d in datasets)
    datasets = [d for d in datasets if counts[d["label"].casefold()] == 1 and d["fields"]]
    questions = []
    for dataset in datasets[:20]:
        label = dataset["label"]
        questions.append(f"Count records in {label} within my permitted data.")
        dimensions = _safe_dimensions([
            f for f in dataset["fields"] if f["type"].lower() in {"dimension", "date"}
        ])
        for dimension in dimensions[:2]:
            questions.append(f"Count records in {label} by {dimension} within my permitted data.")

    return {
        "fields": [{"field_name": "Dataset", "options": [d["label"] for d in datasets[:20]]}] if datasets else [],
        "template": "Count records in {Dataset} within my permitted data." if datasets else None,
        "suggested_questions": questions,
        "scope": "member",
        "guidance_status": "ready" if datasets else "no_authorized_datasets",
        "guidance_message": (
            "Based on your current metadata access. Query-time checks apply. "
            "Unbound tenant parameters and row-value options are withheld."
            if datasets else "No unambiguous, ready datasets are available for guided questions. Contact your Tenant Admin."
        ),
        "approved_dataset_count": len(datasets),
        "approved_field_count": sum(len(d["fields"]) for d in datasets),
    }


def member_guidance(db, user_id: str) -> dict:
    try:
        # A missing registry must not poison the enclosing request transaction.
        with db.begin_nested():
            context = build_semantic_context(db, user_id)
        result = guidance_from_context(context)
        if result["fields"]:
            from app.services.question_builder import builder_catalog
            with db.begin_nested():
                result["builder"] = builder_catalog(db, user_id)
            result["guidance_message"] = "Build a question using your available data. Access is checked again when you run it."
        return result
    except MetadataOnboardingError:
        status = "metadata_or_access_unavailable"
    except Exception:
        status = "access_unverified"
    return {
        **guidance_from_context(""),
        "guidance_status": status,
        "guidance_message": "Guided questions are unavailable until metadata and member access can be verified. Contact your Tenant Admin.",
    }


def execution_outcome(*, succeeded: bool, rows: list | None, failure: str | None,
                      tool_available: bool) -> str:
    if succeeded:
        return "query_completed" if rows else "no_results"
    if failure:
        return failure
    return "general_explanation" if tool_available else "access_denied"
