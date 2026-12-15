"""Tenant-aware semantic control plane.

This module is intentionally domain-neutral.

Resolution precedence:
business_unit > tenant > region > domain > global

The LLM is not required to resolve physical tables/columns. This service returns
business concepts, ambiguity decisions and compatibility checks using tenant-local
semantic definitions. Physical metadata remains in the existing metadata registry.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.data_access import is_concept_allowed


class SemanticControlError(Exception):
    pass


@dataclass(frozen=True)
class SemanticProfile:
    id: str
    profile_name: str
    domain: str | None
    subdomain: str | None
    country_code: str | None
    locale: str | None
    currency_code: str | None
    timezone_name: str | None
    regulatory_profile: str | None
    version: int


@dataclass(frozen=True)
class ResolvedConcept:
    concept_id: str
    concept_key: str
    display_name: str
    concept_type: str
    description: str | None
    scope_type: str
    scope_value: str | None
    score: int


_SCOPE_WEIGHT = {
    "global": 10,
    "domain": 20,
    "region": 30,
    "tenant": 40,
    "business_unit": 50,
}


def normalize_term(value: str) -> str:
    value = (value or "").strip().lower()
    value = re.sub(r"[_\-]+", " ", value)
    value = re.sub(r"[^\w\s%]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def get_active_profile(db: Session, profile_name: str = "default") -> SemanticProfile:
    row = db.execute(
        text(
            """
            SELECT id, profile_name, domain, subdomain, country_code, locale,
                   currency_code, timezone_name, regulatory_profile, version
            FROM semantic_profiles
            WHERE profile_name=:name AND is_active=true
            ORDER BY updated_at DESC
            LIMIT 1
            """
        ),
        {"name": profile_name},
    ).mappings().first()
    if not row:
        raise SemanticControlError(
            "Semantic profile is not configured for this tenant. "
            "Run add_semantic_control_plane.sql first."
        )
    return SemanticProfile(
        id=str(row["id"]),
        profile_name=str(row["profile_name"]),
        domain=row["domain"],
        subdomain=row["subdomain"],
        country_code=row["country_code"],
        locale=row["locale"],
        currency_code=row["currency_code"],
        timezone_name=row["timezone_name"],
        regulatory_profile=row["regulatory_profile"],
        version=int(row["version"] or 1),
    )


def _scope_is_applicable(
    scope_type: str,
    scope_value: str | None,
    profile: SemanticProfile,
    business_unit: str | None,
) -> bool:
    value = (scope_value or "").strip().lower()
    if scope_type == "global":
        return True
    if scope_type == "domain":
        return bool(profile.domain and value == profile.domain.lower())
    if scope_type == "region":
        return bool(profile.country_code and value == profile.country_code.lower())
    if scope_type == "tenant":
        return True
    if scope_type == "business_unit":
        return bool(business_unit and value == business_unit.strip().lower())
    return False


def _score_scope(scope_type: str, priority: int = 0) -> int:
    return _SCOPE_WEIGHT.get(scope_type, 0) * 10000 + int(priority or 0)


def resolve_term(
    db: Session,
    phrase: str,
    *,
    profile_name: str = "default",
    business_unit: str | None = None,
    language_code: str = "en",
) -> dict[str, Any]:
    """Resolve a user phrase into zero, one, or multiple business concepts.

    Returns status:
      resolved   -> exactly one highest-precedence concept
      ambiguous  -> multiple concepts remain valid
      unsupported -> no configured concept matches
    """
    normalized = normalize_term(phrase)
    if not normalized:
        return {"status": "unsupported", "normalized_term": normalized, "candidates": []}

    profile = get_active_profile(db, profile_name)
    rows = db.execute(
        text(
            """
            SELECT
                st.priority,
                st.scope_type,
                st.scope_value,
                sc.id AS concept_id,
                sc.concept_key,
                sc.display_name,
                sc.concept_type,
                sc.description,
                sc.status
            FROM semantic_terms st
            JOIN semantic_concepts sc ON sc.id = st.concept_id
            WHERE st.profile_id=:profile_id
              AND sc.profile_id=:profile_id
              AND st.normalized_term=:term
              AND st.language_code=:language
              AND sc.status='active'
            """
        ),
        {
            "profile_id": profile.id,
            "term": normalized,
            "language": language_code,
        },
    ).mappings().all()

    candidates: list[ResolvedConcept] = []
    for row in rows:
        scope_type = str(row["scope_type"])
        if not _scope_is_applicable(
            scope_type, row["scope_value"], profile, business_unit
        ):
            continue
        candidates.append(
            ResolvedConcept(
                concept_id=str(row["concept_id"]),
                concept_key=str(row["concept_key"]),
                display_name=str(row["display_name"]),
                concept_type=str(row["concept_type"]),
                description=row["description"],
                scope_type=scope_type,
                scope_value=row["scope_value"],
                score=_score_scope(scope_type, int(row["priority"] or 0)),
            )
        )

    if not candidates:
        return {
            "status": "unsupported",
            "normalized_term": normalized,
            "profile": profile.__dict__,
            "candidates": [],
        }

    # If the same concept appears in multiple scopes, keep the strongest one.
    strongest_by_concept: dict[str, ResolvedConcept] = {}
    for item in candidates:
        previous = strongest_by_concept.get(item.concept_key)
        if not previous or item.score > previous.score:
            strongest_by_concept[item.concept_key] = item

    deduped = sorted(
        strongest_by_concept.values(),
        key=lambda x: (-x.score, x.display_name.lower()),
    )
    highest = deduped[0].score
    top = [x for x in deduped if x.score == highest]

    payload = [
        {
            "concept_id": x.concept_id,
            "concept_key": x.concept_key,
            "display_name": x.display_name,
            "concept_type": x.concept_type,
            "description": x.description,
            "scope_type": x.scope_type,
            "scope_value": x.scope_value,
        }
        for x in top
    ]
    return {
        "status": "resolved" if len(top) == 1 else "ambiguous",
        "normalized_term": normalized,
        "profile": profile.__dict__,
        "candidates": payload,
    }


def get_metric(
    db: Session,
    metric_key: str,
    *,
    profile_name: str = "default",
    business_unit: str | None = None,
) -> dict[str, Any] | None:
    profile = get_active_profile(db, profile_name)
    rows = db.execute(
        text(
            """
            SELECT sm.*, sc.description AS concept_description
            FROM semantic_metrics sm
            JOIN semantic_concepts sc ON sc.id=sm.concept_id
            WHERE sm.profile_id=:profile_id
              AND sm.metric_key=:metric_key
              AND sm.status='active'
            """
        ),
        {"profile_id": profile.id, "metric_key": metric_key},
    ).mappings().all()

    applicable = [
        r for r in rows
        if _scope_is_applicable(
            str(r["scope_type"]), r["scope_value"], profile, business_unit
        )
    ]
    if not applicable:
        return None

    applicable.sort(
        key=lambda r: _score_scope(str(r["scope_type"])),
        reverse=True,
    )
    return dict(applicable[0])


def get_dimension(
    db: Session,
    dimension_key: str,
    *,
    profile_name: str = "default",
    business_unit: str | None = None,
) -> dict[str, Any] | None:
    profile = get_active_profile(db, profile_name)
    rows = db.execute(
        text(
            """
            SELECT sd.*, sc.description AS concept_description
            FROM semantic_dimensions sd
            JOIN semantic_concepts sc ON sc.id=sd.concept_id
            WHERE sd.profile_id=:profile_id
              AND sd.dimension_key=:dimension_key
              AND sd.status='active'
            """
        ),
        {"profile_id": profile.id, "dimension_key": dimension_key},
    ).mappings().all()

    applicable = [
        r for r in rows
        if _scope_is_applicable(
            str(r["scope_type"]), r["scope_value"], profile, business_unit
        )
    ]
    if not applicable:
        return None

    applicable.sort(
        key=lambda r: _score_scope(str(r["scope_type"])),
        reverse=True,
    )
    return dict(applicable[0])


def validate_metric_dimension(
    db: Session,
    metric_key: str,
    dimension_key: str,
    *,
    profile_name: str = "default",
    business_unit: str | None = None,
) -> dict[str, Any]:
    """Deterministically verify whether a metric may be grouped by a dimension.

    Absence of a compatibility record is *not* treated as permission.
    """
    metric = get_metric(
        db, metric_key, profile_name=profile_name, business_unit=business_unit
    )
    dimension = get_dimension(
        db, dimension_key, profile_name=profile_name, business_unit=business_unit
    )

    if not metric:
        return {
            "status": "blocked",
            "reason": f"Metric '{metric_key}' is not defined for this tenant context.",
        }
    if not dimension:
        return {
            "status": "blocked",
            "reason": f"Dimension '{dimension_key}' is not defined for this tenant context.",
        }

    profile = get_active_profile(db, profile_name)
    row = db.execute(
        text(
            """
            SELECT is_allowed, requires_review, reason
            FROM semantic_compatibility
            WHERE profile_id=:profile_id
              AND metric_id=:metric_id
              AND dimension_id=:dimension_id
            LIMIT 1
            """
        ),
        {
            "profile_id": profile.id,
            "metric_id": metric["id"],
            "dimension_id": dimension["id"],
        },
    ).mappings().first()

    if not row:
        return {
            "status": "blocked",
            "reason": (
                f"No approved compatibility rule exists for "
                f"'{metric['display_name']}' by '{dimension['display_name']}'."
            ),
        }

    if not bool(row["is_allowed"]):
        return {
            "status": "blocked",
            "reason": row["reason"] or "This metric/dimension combination is not allowed.",
        }

    if bool(row["requires_review"]):
        return {
            "status": "review",
            "reason": row["reason"] or "This combination requires human review.",
        }

    return {
        "status": "allowed",
        "reason": row["reason"] or "Approved semantic compatibility.",
        "metric": {
            "metric_key": metric["metric_key"],
            "display_name": metric["display_name"],
            "semantic_version": metric["semantic_version"],
        },
        "dimension": {
            "dimension_key": dimension["dimension_key"],
            "display_name": dimension["display_name"],
            "semantic_version": dimension["semantic_version"],
        },
    }


def current_semantic_version(
    db: Session,
    *,
    profile_name: str = "default",
) -> int:
    profile = get_active_profile(db, profile_name)
    latest = db.execute(
        text(
            """
            SELECT max(version_number)
            FROM semantic_versions
            WHERE profile_id=:profile_id
            """
        ),
        {"profile_id": profile.id},
    ).scalar()
    return int(latest or profile.version or 1)


def list_concepts(
    db: Session,
    *,
    profile_name: str = "default",
    concept_types: Iterable[str] | None = None,
) -> list[dict[str, Any]]:
    profile = get_active_profile(db, profile_name)
    params: dict[str, Any] = {"profile_id": profile.id}
    sql = """
        SELECT concept_key, display_name, concept_type, description,
               scope_type, scope_value, semantic_version
        FROM semantic_concepts
        WHERE profile_id=:profile_id AND status='active'
    """
    if concept_types:
        types = list(concept_types)
        if types:
            sql += " AND concept_type = ANY(:types)"
            params["types"] = types
    sql += " ORDER BY display_name"
    return [dict(x) for x in db.execute(text(sql), params).mappings().all()]


def _contains_normalized_phrase(question: str, phrase: str) -> bool:
    q = f" {normalize_term(question)} "
    p = normalize_term(phrase)
    return bool(p and f" {p} " in q)


def _rewrite_question_term(question: str, term: str, replacement: str) -> str:
    pattern = re.compile(r"(?i)(?<![A-Za-z0-9_])" + re.escape(term.strip()) + r"(?![A-Za-z0-9_])")
    rewritten, count = pattern.subn(replacement, question, count=1)
    return re.sub(r"\s+", " ", rewritten).strip() if count else question.strip()


def resolve_question_terms(
    db: Session,
    question: str,
    *,
    user_id: str | None = None,
    profile_name: str = "default",
    business_unit: str | None = None,
    language_code: str = "en",
) -> dict[str, Any]:
    """Resolve only tenant-configured terminology found in the question."""
    profile = get_active_profile(db, profile_name)
    rows = db.execute(
        text(
            """
            SELECT st.term, st.normalized_term, st.priority, st.scope_type, st.scope_value,
                   sc.id AS concept_id, sc.concept_key, sc.display_name,
                   sc.concept_type, sc.description,
                   length(st.normalized_term) AS normalized_term_length
            FROM semantic_terms st
            JOIN semantic_concepts sc ON sc.id=st.concept_id
            WHERE st.profile_id=:profile_id
              AND sc.profile_id=:profile_id
              AND st.language_code=:language
              AND sc.status='active'

            UNION ALL

            SELECT l.term, l.normalized_term,
                   CASE WHEN l.status='approved' THEN 95 ELSE 80 END AS priority,
                   'tenant' AS scope_type, NULL AS scope_value,
                   sc.id AS concept_id, sc.concept_key, sc.display_name,
                   sc.concept_type, sc.description,
                   length(l.normalized_term) AS normalized_term_length
            FROM semantic_term_learning l
            JOIN semantic_concepts sc ON sc.id=l.concept_id
            WHERE l.profile_id=:profile_id
              AND sc.profile_id=:profile_id
              AND sc.status='active'
              AND (
                l.status='approved'
                OR (l.status='learned' AND l.confidence >= 0.90)
              )

            ORDER BY normalized_term_length DESC, priority DESC
            """
        ),
        {"profile_id": profile.id, "language": language_code},
    ).mappings().all()

    if not rows:
        return {"status": "unconfigured", "profile": profile.__dict__, "matches": [],
                "clarification_question": None, "clarification_options": []}

    matched_rows = [
        r for r in rows
        if _contains_normalized_phrase(question, str(r["normalized_term"] or r["term"]))
        and _scope_is_applicable(str(r["scope_type"]), r["scope_value"], profile, business_unit)
        and is_concept_allowed(
            db, user_id, str(r["concept_id"]), str(r["concept_type"])
        )
    ]
    if not matched_rows:
        return {"status": "no_match", "profile": profile.__dict__, "matches": [],
                "clarification_question": None, "clarification_options": []}

    grouped: dict[str, list[Any]] = {}
    for r in matched_rows:
        key = normalize_term(str(r["normalized_term"] or r["term"]))
        grouped.setdefault(key, []).append(r)

    keys = sorted(grouped, key=lambda x: (-len(x.split()), -len(x)))
    selected_keys: list[str] = []
    for key in keys:
        if any(f" {key} " in f" {longer} " for longer in selected_keys):
            continue
        selected_keys.append(key)

    matches: list[dict[str, Any]] = []
    ambiguous_match = None
    for key in selected_keys:
        candidates = grouped[key]
        best_by_concept = {}
        for r in candidates:
            score = _score_scope(str(r["scope_type"]), int(r["priority"] or 0))
            ck = str(r["concept_key"])
            if ck not in best_by_concept or score > best_by_concept[ck][0]:
                best_by_concept[ck] = (score, r)

        best = sorted(best_by_concept.values(), key=lambda x: -x[0])
        highest = best[0][0]
        top = [r for score, r in best if score == highest]
        item = {
            "term": str(top[0]["term"]),
            "normalized_term": key,
            "status": "resolved" if len(top) == 1 else "ambiguous",
            "candidates": [{
                "concept_id": str(r["concept_id"]),
                "concept_key": str(r["concept_key"]),
                "display_name": str(r["display_name"]),
                "concept_type": str(r["concept_type"]),
                "description": r["description"],
                "scope_type": str(r["scope_type"]),
                "scope_value": r["scope_value"],
            } for r in top],
        }
        matches.append(item)
        if len(top) > 1 and ambiguous_match is None:
            ambiguous_match = item

    if ambiguous_match:
        options = [
            _rewrite_question_term(question, ambiguous_match["term"], c["display_name"])
            for c in ambiguous_match["candidates"]
        ]
        options = list(dict.fromkeys(x for x in options if x and x.strip()))
        return {
            "status": "ambiguous",
            "profile": profile.__dict__,
            "matches": matches,
            "clarification_question": (
                f'"{ambiguous_match["term"]}" has more than one approved meaning '
                "for this tenant. Which meaning should I use?"
            ),
            "clarification_options": options,
        }

    return {"status": "resolved", "profile": profile.__dict__, "matches": matches,
            "clarification_question": None, "clarification_options": []}


def validate_resolved_question_compatibility(
    db: Session,
    resolution: dict[str, Any],
    *,
    profile_name: str = "default",
) -> dict[str, Any]:
    """Validate configured metric/dimension pairs deterministically."""
    if resolution.get("status") != "resolved":
        return {"status": "not_applicable"}

    candidates = [
        m["candidates"][0] for m in resolution.get("matches", [])
        if m.get("status") == "resolved" and m.get("candidates")
    ]
    metrics = [c for c in candidates if c.get("concept_type") == "metric"]
    dimensions = [c for c in candidates if c.get("concept_type") == "dimension"]
    if not metrics or not dimensions:
        return {"status": "not_applicable"}

    profile = get_active_profile(db, profile_name)
    metric_row = db.execute(
        text("""SELECT metric_key FROM semantic_metrics
                WHERE profile_id=:p AND concept_id=:c AND status='active'
                ORDER BY semantic_version DESC LIMIT 1"""),
        {"p": profile.id, "c": metrics[0]["concept_id"]},
    ).mappings().first()
    if not metric_row:
        return {"status": "not_applicable"}

    checks = []
    for dim in dimensions:
        dim_row = db.execute(
            text("""SELECT dimension_key FROM semantic_dimensions
                    WHERE profile_id=:p AND concept_id=:c AND status='active'
                    ORDER BY semantic_version DESC LIMIT 1"""),
            {"p": profile.id, "c": dim["concept_id"]},
        ).mappings().first()
        if dim_row:
            checks.append(validate_metric_dimension(
                db, str(metric_row["metric_key"]), str(dim_row["dimension_key"]),
                profile_name=profile_name
            ))
    blocked = next((x for x in checks if x.get("status") == "blocked"), None)
    if blocked:
        return blocked
    review = next((x for x in checks if x.get("status") == "review"), None)
    if review:
        return review
    return {"status": "allowed", "checks": checks} if checks else {"status": "not_applicable"}


def build_business_semantic_context(
    db: Session,
    *,
    user_id: str | None = None,
    profile_name: str = "default",
    limit: int = 80,
) -> str:
    """Safe tenant business definitions; never physical metadata."""
    profile = get_active_profile(db, profile_name)
    rows = db.execute(
        text("""SELECT id, concept_key, display_name, concept_type, description
                FROM semantic_concepts
                WHERE profile_id=:p AND status='active'
                ORDER BY display_name LIMIT :lim"""),
        {"p": profile.id, "lim": int(max(1, min(limit, 200)))},
    ).mappings().all()
    if not rows:
        return ""
    lines = [
        "TENANT BUSINESS SEMANTICS — approved definitions only.",
        "These definitions override generic industry assumptions.",
    ]
    for r in rows:
        if not is_concept_allowed(db, user_id, str(r["id"]), str(r["concept_type"])):
            continue
        desc = (r["description"] or "").strip()
        suffix = f" — {desc}" if desc else ""
        lines.append(f'- {r["concept_type"].upper()} {r["concept_key"]}: {r["display_name"]}{suffix}')
    return "\n".join(lines)
