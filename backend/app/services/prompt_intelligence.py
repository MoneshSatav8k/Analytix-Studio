"""Deterministic prompt coaching for Ask AI.

No external LLM is called here. Suggestions are built only from the user's
question, tenant industry, and approved semantic labels/opaque IDs. Physical
metadata is never exposed to the browser or to an LLM.
"""
from __future__ import annotations

import re
from typing import Any

from app.services.intent_context import extract_analytical_intent

_STOP = {
    "show", "give", "get", "tell", "me", "the", "a", "an", "of", "for", "to",
    "in", "on", "by", "with", "and", "or", "please", "what", "which", "is", "are",
    "our", "my", "data", "report", "analysis", "analyze", "analyse",
}


def _norm_token(token: str) -> str:
    t = re.sub(r"[^a-z0-9]+", "", token.lower())
    # Tiny deterministic normalizer: enough to make claim/claims and policy/policies
    # match without an NLP model.
    if t.endswith("ies") and len(t) > 4:
        t = t[:-3] + "y"
    elif t.endswith("s") and not t.endswith("ss") and len(t) > 3:
        t = t[:-1]
    return t


def _tokens(text: str) -> set[str]:
    return {
        tok for tok in (_norm_token(x) for x in re.findall(r"[A-Za-z0-9_]+", text or ""))
        if tok and tok not in _STOP
    }


def _approved_labels(semantic_context: str) -> tuple[list[str], list[dict[str, str]]]:
    datasets: list[str] = []
    fields: list[dict[str, str]] = []
    for raw in (semantic_context or "").splitlines():
        line = raw.strip()
        # Support both generations of the semantic registry format.
        m = re.match(r"- (?:DATASET|TABLE)\s+tbl_[A-Za-z0-9]+\s+—\s+(.+?)(?::\s.*)?$", line)
        if m:
            datasets.append(m.group(1).strip())
            continue
        m = re.match(r"- FIELD\s+fld_[A-Za-z0-9]+\s+—\s+(.+?)\s+\[([^\]]+)\]", line)
        if not m:
            # Backward compatibility with the earlier '(type)' formatter.
            m2 = re.match(r"- FIELD\s+fld_[A-Za-z0-9]+\s+—\s+(.+?)\s+\(([^\)]+)\)", line)
            if m2:
                fields.append({"label": m2.group(1).strip(), "type": m2.group(2).strip()})
            continue
        fields.append({"label": m.group(1).strip(), "type": m.group(2).strip()})
    return datasets[:12], fields[:80]


def _field_score(question_tokens: set[str], label: str) -> int:
    label_tokens = _tokens(label)
    if not question_tokens or not label_tokens:
        return 0
    overlap = question_tokens & label_tokens
    score = 12 * len(overlap)
    # Partial-token matching helps 'claim' match 'claims incurred' after normalization
    # and handles labels such as loss_ratio / policy_count.
    for q in question_tokens:
        for f in label_tokens:
            if q == f:
                continue
            if len(q) >= 4 and (q in f or f in q):
                score += 4
    low = label.lower()
    # When a user asks for a business noun without a measure ('show claims'),
    # counts are the safest first suggestion; amounts/ratios remain alternatives.
    if any(x in low for x in ["count", "number", "total", "amount", "ratio", "rate", "premium", "incurred", "paid", "balance"]):
        score += 2
    return score


def _rank_relevant_fields(question: str, fields: list[dict[str, str]]) -> list[str]:
    qtokens = _tokens(question)
    ranked = sorted(
        (( _field_score(qtokens, f["label"]), idx, f["label"]) for idx, f in enumerate(fields)),
        key=lambda x: (-x[0], x[1]),
    )
    positive = [label for score, _, label in ranked if score > 0]
    return positive


def _dimension_candidates(fields: list[dict[str, str]]) -> list[str]:
    preferred = ["region", "product", "status", "segment", "branch", "state", "category", "channel", "month", "year", "date"]
    out: list[tuple[int, str]] = []
    for f in fields:
        label = f["label"]
        low = label.lower()
        hit = next((i for i, word in enumerate(preferred) if word in low), None)
        if hit is not None:
            out.append((hit, label))
    out.sort(key=lambda x: x[0])
    return [x[1] for x in out]


def _looks_measure(label: str) -> bool:
    low = label.lower()
    return any(x in low for x in [
        "count", "number", "total", "amount", "ratio", "rate", "premium", "incurred",
        "paid", "balance", "revenue", "sales", "average", "avg", "sum", "value", "cost",
    ])


def _best_metric(relevant: list[str], fields: list[dict[str, str]]) -> str | None:
    if relevant:
        measure = next((x for x in relevant if _looks_measure(x)), None)
        return measure or relevant[0]
    return None


def _question_mentions_dimension(question: str, dimensions: list[str]) -> str | None:
    q = _tokens(question)
    for d in dimensions:
        dt = _tokens(d)
        # A multi-word dimension is considered explicitly requested only when
        # all of its meaningful words are present. This prevents "show claims"
        # from being misread as "Claim Status" merely because both contain claim.
        if dt and dt.issubset(q):
            return d
    return None


def _domain_examples(industry: str) -> list[str]:
    # These are only fallback examples when no approved semantic fields are available.
    key = (industry or "").strip().lower()
    if "insurance" in key:
        return ["Show claim count by region.", "Show loss ratio by region.", "Show the monthly claims trend."]
    if "bank" in key or "financial" in key:
        return ["Show deposit growth by region.", "Show loan balances by branch.", "Show the monthly delinquency trend."]
    if "health" in key:
        return ["Show admissions by department.", "Show average length of stay by facility."]
    if "retail" in key:
        return ["Show revenue by region.", "Show sales by product category."]
    return ["Show the main KPI by category.", "Show the monthly trend for the main KPI."]


def _clean_user_subject(question: str) -> tuple[str | None, bool]:
    """Extract the business concept the user actually typed.

    Examples:
      'show claims' -> ('claims', False)
      'show me loss ratio by' -> ('loss ratio', True)
      'show loss ratio by region' -> ('loss ratio', False)

    This prevents the coach from replacing an explicit user metric with an
    unrelated first semantic field such as Account ID.
    """
    text = re.sub(r"\s+", " ", (question or "").strip())
    low = text.lower()
    trailing_by = bool(re.search(r"\bby\s*$", low))

    # Remove common analytical lead-in words only; preserve the user's business phrase.
    subject = re.sub(
        r"^(?:please\s+)?(?:show|give|get|tell)\s+(?:me\s+)?(?:the\s+)?",
        "",
        text,
        flags=re.I,
    ).strip()

    # Cut explicit grouping/time phrases from the subject.
    subject = re.split(r"\s+by\s+|\s+for\s+|\s+over\s+time\b|\s+trend\b", subject, maxsplit=1, flags=re.I)[0].strip()
    subject = re.sub(r"\b(by|for|of|in|on)\s*$", "", subject, flags=re.I).strip()
    if not subject or len(_tokens(subject)) == 0:
        return None, trailing_by
    return subject, trailing_by


def _label_similarity(subject: str, label: str) -> int:
    """Score how closely an approved semantic label matches the user's subject."""
    st = _tokens(subject)
    lt = _tokens(label)
    if not st or not lt:
        return 0
    overlap = st & lt
    score = 20 * len(overlap)
    if st == lt:
        score += 60
    # Prefer labels containing the complete user phrase, e.g. loss ratio -> Loss Ratio Pct.
    sn = " ".join(sorted(st))
    ln = " ".join(sorted(lt))
    if all(any(q == f or (len(q) >= 4 and (q in f or f in q)) for f in lt) for q in st):
        score += 30
    return score


def _matched_metric_from_subject(subject: str | None, fields: list[dict[str, str]]) -> str | None:
    if not subject:
        return None
    ranked = sorted(
        ((_label_similarity(subject, f["label"]), i, f["label"]) for i, f in enumerate(fields)),
        key=lambda x: (-x[0], x[1]),
    )
    if ranked and ranked[0][0] >= 20:
        return ranked[0][2]
    return None


def _safe_dimensions(fields: list[dict[str, str]]) -> list[str]:
    """Return human business dimensions and reject IDs/audit/technical fields."""
    preferred = [
        "region", "product line", "product", "status", "segment", "branch", "state",
        "category", "channel", "month", "quarter", "year", "date", "lob", "department",
    ]
    blocked = [" id", "_id", "identifier", "key", "created", "updated", "timestamp", "gold updated"]
    ranked: list[tuple[int, int, str]] = []
    for idx, f in enumerate(fields):
        label = f["label"].strip()
        low = f" {label.lower()} "
        if any(b in low for b in blocked):
            continue
        hit = next((i for i, word in enumerate(preferred) if word in low), None)
        if hit is not None:
            ranked.append((hit, idx, label))
    ranked.sort(key=lambda x: (x[0], x[1]))
    out: list[str] = []
    seen: set[str] = set()
    for _, _, label in ranked:
        key = label.lower()
        if key not in seen:
            seen.add(key)
            out.append(label)
    return out


def analyze_prompt(question: str, industry: str, semantic_context: str = "", semantic_resolution: dict[str, Any] | None = None) -> dict[str, Any]:
    text = (question or "").strip()
    semantic_resolution = semantic_resolution or {}
    if semantic_resolution.get("status") == "ambiguous":
        options = list(semantic_resolution.get("clarification_options") or [])
        clarification = semantic_resolution.get("clarification_question") or "Please choose the intended business meaning."
        return {
            "quality_score": 35,
            "quality": "weak",
            "needs_clarification": True,
            "reasons": [clarification],
            "improved_prompt": options[0] if options else text,
            "suggestions": options[:4],
            "recommended_visualization": "table",
            "intent": extract_analytical_intent(text),
            "approved_dataset_count": 0,
            "approved_field_count": 0,
            "semantic_status": "ambiguous",
        }

    intent = extract_analytical_intent(text)
    datasets, fields = _approved_labels(semantic_context)
    relevant = _rank_relevant_fields(text, fields)
    dimensions = _safe_dimensions(fields)

    subject, trailing_by = _clean_user_subject(text)
    explicit_metric = _matched_metric_from_subject(subject, fields)

    # If the user explicitly typed a business concept, keep it as the anchor.
    # We only replace it with an approved label when there is a close semantic match.
    anchor = explicit_metric or subject

    score = 100
    reasons: list[str] = []
    if len(text.split()) < 4:
        score -= 25
        reasons.append("The question is short.")
    if not anchor:
        score -= 30
        reasons.append("The requested metric is not clear.")
    if trailing_by:
        score -= 15
        reasons.append("Choose how you want to group the result.")
    score = max(0, min(100, score))

    suggestions: list[str] = []
    improved = text

    # Case 1: user typed an unfinished grouping question: 'loss ratio by ...'
    # Preserve exactly that business concept and only propose approved dimensions.
    if anchor and trailing_by:
        for dim in dimensions[:4]:
            suggestions.append(f"Show {anchor} by {dim}.")

    # Case 2: user typed a clear concept but no grouping yet.
    elif anchor:
        # Prefer approved business dimensions, not IDs.
        for dim in dimensions[:3]:
            # Avoid odd self-grouping like 'Region by Region'.
            if _tokens(dim) and _tokens(dim).issubset(_tokens(anchor)):
                continue
            suggestions.append(f"Show {anchor} by {dim}.")

        # If the user entered a broad noun such as 'claims', provide close approved
        # measures that contain the same concept, but never unrelated fields.
        subject_tokens = _tokens(subject or "")
        close = []
        for f in fields:
            label = f["label"]
            if subject_tokens & _tokens(label):
                close.append(label)
        for label in close:
            if anchor and label.lower() == str(anchor).lower():
                continue
            if _looks_measure(label):
                suggestions.append(f"Show {label}.")
            else:
                suggestions.append(f"Show the distribution of {label}.")
            if len(suggestions) >= 5:
                break

        if not suggestions:
            suggestions.append(f"Show {anchor}.")

    # Only when the user has not expressed a usable concept at all should we show
    # generic domain examples.
    elif not fields:
        suggestions.extend(_domain_examples(industry))

    unique: list[str] = []
    seen: set[str] = set()
    for s in suggestions:
        s = re.sub(r"\s+", " ", s).strip()
        key = s.lower()
        if s and key not in seen and key != text.lower():
            seen.add(key)
            unique.append(s)
        if len(unique) >= 4:
            break

    if unique:
        improved = unique[0]

    return {
        "quality_score": score,
        "quality": "good" if score >= 80 else "needs_improvement" if score >= 50 else "weak",
        "needs_clarification": trailing_by or score < 50,
        "reasons": reasons,
        "improved_prompt": improved,
        "suggestions": unique,
        "recommended_visualization": intent.get("suggested_visualization") or "table",
        "intent": intent,
        "approved_dataset_count": len(datasets),
        "approved_field_count": len(fields),
    }
