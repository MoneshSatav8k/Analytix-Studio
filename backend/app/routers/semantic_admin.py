"""Tenant Semantic Model administration.

This router is tenant-local and domain-neutral. It lets a tenant administrator
configure business concepts, synonyms, metrics, dimensions and approved
metric/dimension combinations without changing Python code.

No physical source names or credentials are sent to the LLM here. The semantic
model remains inside the tenant database.
"""
from __future__ import annotations

from typing import Any
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import get_db
from app.services.rbac import require_permission
from app.services.tenant_resolver import TenantContext
from app.services.audit import log_event
from app.services.semantic_control import normalize_term, get_active_profile

router = APIRouter(prefix="/semantic-admin", tags=["semantic-admin"])


def _strip(v):
    return v.strip() if isinstance(v, str) else v


class ProfileUpdate(BaseModel):
    domain: str | None = None
    subdomain: str | None = None
    country_code: str | None = None
    locale: str | None = None
    currency_code: str | None = None
    timezone_name: str | None = None
    regulatory_profile: str | None = None
    _strip_fields = field_validator(
        "domain", "subdomain", "country_code", "locale",
        "currency_code", "timezone_name", "regulatory_profile",
        mode="before",
    )(_strip)


class ConceptIn(BaseModel):
    concept_key: str
    display_name: str
    concept_type: str
    description: str | None = None
    scope_type: str = "tenant"
    scope_value: str | None = None
    _strip_fields = field_validator(
        "concept_key", "display_name", "concept_type",
        "description", "scope_type", "scope_value",
        mode="before",
    )(_strip)


class TermIn(BaseModel):
    concept_key: str
    term: str
    language_code: str = "en"
    priority: int = 100
    is_primary: bool = False
    scope_type: str = "tenant"
    scope_value: str | None = None
    _strip_fields = field_validator(
        "concept_key", "term", "language_code", "scope_type", "scope_value",
        mode="before",
    )(_strip)


class MetricIn(BaseModel):
    concept_key: str
    metric_key: str
    display_name: str
    description: str | None = None
    formula_expression: str | None = None
    aggregation_type: str | None = None
    unit_type: str | None = None
    format_pattern: str | None = None
    numerator_concept_key: str | None = None
    denominator_concept_key: str | None = None
    default_time_grain: str | None = None
    scope_type: str = "tenant"
    scope_value: str | None = None
    _strip_fields = field_validator(
        "concept_key", "metric_key", "display_name", "description",
        "formula_expression", "aggregation_type", "unit_type", "format_pattern",
        "numerator_concept_key", "denominator_concept_key", "default_time_grain",
        "scope_type", "scope_value",
        mode="before",
    )(_strip)


class DimensionIn(BaseModel):
    concept_key: str
    dimension_key: str
    display_name: str
    description: str | None = None
    data_category: str | None = None
    scope_type: str = "tenant"
    scope_value: str | None = None
    _strip_fields = field_validator(
        "concept_key", "dimension_key", "display_name", "description",
        "data_category", "scope_type", "scope_value",
        mode="before",
    )(_strip)


class CompatibilityIn(BaseModel):
    metric_key: str
    dimension_key: str
    is_allowed: bool = True
    requires_review: bool = False
    reason: str | None = None
    _strip_fields = field_validator(
        "metric_key", "dimension_key", "reason", mode="before"
    )(_strip)


class ImportModelIn(BaseModel):
    profile: dict[str, Any] | None = None
    concepts: list[ConceptIn] = Field(default_factory=list)
    terms: list[TermIn] = Field(default_factory=list)
    metrics: list[MetricIn] = Field(default_factory=list)
    dimensions: list[DimensionIn] = Field(default_factory=list)
    compatibility: list[CompatibilityIn] = Field(default_factory=list)


def _profile_id(db: Session) -> str:
    return get_active_profile(db).id


def _concept_id(db: Session, profile_id: str, concept_key: str) -> str:
    row = db.execute(
        text(
            """
            SELECT id FROM semantic_concepts
            WHERE profile_id=:profile_id
              AND concept_key=:concept_key
              AND status='active'
            ORDER BY
              CASE scope_type
                WHEN 'business_unit' THEN 5
                WHEN 'tenant' THEN 4
                WHEN 'region' THEN 3
                WHEN 'domain' THEN 2
                ELSE 1
              END DESC,
              semantic_version DESC
            LIMIT 1
            """
        ),
        {"profile_id": profile_id, "concept_key": concept_key},
    ).mappings().first()
    if not row:
        raise HTTPException(status_code=400, detail=f"Unknown concept_key '{concept_key}'")
    return str(row["id"])


def _metric_id(db: Session, profile_id: str, metric_key: str) -> str:
    row = db.execute(
        text(
            """
            SELECT id FROM semantic_metrics
            WHERE profile_id=:profile_id AND metric_key=:metric_key AND status='active'
            ORDER BY semantic_version DESC LIMIT 1
            """
        ),
        {"profile_id": profile_id, "metric_key": metric_key},
    ).mappings().first()
    if not row:
        raise HTTPException(status_code=400, detail=f"Unknown metric_key '{metric_key}'")
    return str(row["id"])


def _dimension_id(db: Session, profile_id: str, dimension_key: str) -> str:
    row = db.execute(
        text(
            """
            SELECT id FROM semantic_dimensions
            WHERE profile_id=:profile_id AND dimension_key=:dimension_key AND status='active'
            ORDER BY semantic_version DESC LIMIT 1
            """
        ),
        {"profile_id": profile_id, "dimension_key": dimension_key},
    ).mappings().first()
    if not row:
        raise HTTPException(status_code=400, detail=f"Unknown dimension_key '{dimension_key}'")
    return str(row["id"])


@router.get("/model")
def get_model(
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
    db: Session = Depends(get_db),
):
    profile = get_active_profile(db)
    pid = profile.id
    concepts = db.execute(
        text(
            """
            SELECT concept_key, display_name, concept_type, description,
                   scope_type, scope_value, semantic_version, status
            FROM semantic_concepts
            WHERE profile_id=:pid AND status <> 'deprecated'
            ORDER BY display_name
            """
        ), {"pid": pid}
    ).mappings().all()
    terms = db.execute(
        text(
            """
            SELECT sc.concept_key, st.term, st.normalized_term, st.language_code,
                   st.priority, st.is_primary, st.scope_type, st.scope_value
            FROM semantic_terms st
            JOIN semantic_concepts sc ON sc.id=st.concept_id
            WHERE st.profile_id=:pid
            ORDER BY st.term, st.priority DESC
            """
        ), {"pid": pid}
    ).mappings().all()
    metrics = db.execute(
        text(
            """
            SELECT sc.concept_key, sm.metric_key, sm.display_name, sm.description,
                   sm.formula_expression, sm.aggregation_type, sm.unit_type,
                   sm.format_pattern, sm.numerator_concept_key,
                   sm.denominator_concept_key, sm.default_time_grain,
                   sm.scope_type, sm.scope_value, sm.semantic_version, sm.status
            FROM semantic_metrics sm
            JOIN semantic_concepts sc ON sc.id=sm.concept_id
            WHERE sm.profile_id=:pid AND sm.status <> 'deprecated'
            ORDER BY sm.display_name
            """
        ), {"pid": pid}
    ).mappings().all()
    dimensions = db.execute(
        text(
            """
            SELECT sc.concept_key, sd.dimension_key, sd.display_name,
                   sd.description, sd.data_category, sd.scope_type,
                   sd.scope_value, sd.semantic_version, sd.status
            FROM semantic_dimensions sd
            JOIN semantic_concepts sc ON sc.id=sd.concept_id
            WHERE sd.profile_id=:pid AND sd.status <> 'deprecated'
            ORDER BY sd.display_name
            """
        ), {"pid": pid}
    ).mappings().all()
    compatibility = db.execute(
        text(
            """
            SELECT sm.metric_key, sd.dimension_key, c.is_allowed,
                   c.requires_review, c.reason
            FROM semantic_compatibility c
            JOIN semantic_metrics sm ON sm.id=c.metric_id
            JOIN semantic_dimensions sd ON sd.id=c.dimension_id
            WHERE c.profile_id=:pid
            ORDER BY sm.metric_key, sd.dimension_key
            """
        ), {"pid": pid}
    ).mappings().all()

    return {
        "profile": profile.__dict__,
        "concepts": [dict(x) for x in concepts],
        "terms": [dict(x) for x in terms],
        "metrics": [dict(x) for x in metrics],
        "dimensions": [dict(x) for x in dimensions],
        "compatibility": [dict(x) for x in compatibility],
    }


@router.put("/profile")
def update_profile(
    body: ProfileUpdate,
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
    db: Session = Depends(get_db),
):
    pid = _profile_id(db)
    db.execute(
        text(
            """
            UPDATE semantic_profiles
            SET domain=:domain,
                subdomain=:subdomain,
                country_code=:country_code,
                locale=:locale,
                currency_code=:currency_code,
                timezone_name=:timezone_name,
                regulatory_profile=:regulatory_profile,
                version=version+1,
                updated_at=now()
            WHERE id=:pid
            """
        ),
        {**body.model_dump(), "pid": pid},
    )
    db.commit()
    log_event(
        db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        action="semantic.profile_updated",
        details=body.model_dump(),
    )
    return {"status": "ok"}


def _upsert_concept(db: Session, body: ConceptIn) -> None:
    pid = _profile_id(db)
    db.execute(
        text(
            """
            INSERT INTO semantic_concepts(
                profile_id, concept_key, display_name, concept_type,
                description, scope_type, scope_value
            )
            VALUES (
                :pid, :concept_key, :display_name, :concept_type,
                :description, :scope_type, :scope_value
            )
            ON CONFLICT (
                profile_id, concept_key, scope_type, (COALESCE(scope_value, ''))
            )
            DO UPDATE SET
                display_name=EXCLUDED.display_name,
                concept_type=EXCLUDED.concept_type,
                description=EXCLUDED.description,
                semantic_version=semantic_concepts.semantic_version+1,
                status='active',
                updated_at=now()
            """
        ),
        {**body.model_dump(), "pid": pid},
    )


@router.post("/concepts")
def upsert_concept(
    body: ConceptIn,
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
    db: Session = Depends(get_db),
):
    _upsert_concept(db, body)
    db.commit()
    log_event(
        db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        action="semantic.concept_saved",
        details={"concept_key": body.concept_key},
    )
    return {"status": "ok", "concept_key": body.concept_key}


def _upsert_term(db: Session, body: TermIn) -> None:
    pid = _profile_id(db)
    concept_id = _concept_id(db, pid, body.concept_key)
    normalized = normalize_term(body.term)
    # Same concept+term+scope is updated. A different concept can intentionally
    # use the same term, which is how ambiguity is represented.
    existing = db.execute(
        text(
            """
            SELECT id
            FROM semantic_terms
            WHERE profile_id=:pid AND concept_id=:concept_id
              AND normalized_term=:normalized
              AND language_code=:language
              AND scope_type=:scope_type
              AND COALESCE(scope_value,'')=COALESCE(:scope_value,'')
            LIMIT 1
            """
        ),
        {
            "pid": pid, "concept_id": concept_id, "normalized": normalized,
            "language": body.language_code, "scope_type": body.scope_type,
            "scope_value": body.scope_value,
        },
    ).mappings().first()
    if existing:
        db.execute(
            text(
                """
                UPDATE semantic_terms
                SET term=:term, priority=:priority, is_primary=:is_primary,
                    scope_value=:scope_value
                WHERE id=:id
                """
            ),
            {**body.model_dump(), "id": existing["id"]},
        )
    else:
        db.execute(
            text(
                """
                INSERT INTO semantic_terms(
                    profile_id, concept_id, term, normalized_term,
                    language_code, priority, is_primary, scope_type, scope_value
                )
                VALUES (
                    :pid, :concept_id, :term, :normalized,
                    :language_code, :priority, :is_primary, :scope_type, :scope_value
                )
                """
            ),
            {
                **body.model_dump(), "pid": pid, "concept_id": concept_id,
                "normalized": normalized,
            },
        )


@router.post("/terms")
def upsert_term(
    body: TermIn,
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
    db: Session = Depends(get_db),
):
    _upsert_term(db, body)
    db.commit()
    log_event(
        db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        action="semantic.term_saved",
        details={"concept_key": body.concept_key, "term": body.term},
    )
    return {"status": "ok"}


def _upsert_metric(db: Session, body: MetricIn) -> None:
    pid = _profile_id(db)
    concept_id = _concept_id(db, pid, body.concept_key)
    db.execute(
        text(
            """
            INSERT INTO semantic_metrics(
                profile_id, concept_id, metric_key, display_name, description,
                formula_expression, aggregation_type, unit_type, format_pattern,
                numerator_concept_key, denominator_concept_key, default_time_grain,
                scope_type, scope_value
            )
            VALUES (
                :pid, :concept_id, :metric_key, :display_name, :description,
                :formula_expression, :aggregation_type, :unit_type, :format_pattern,
                :numerator_concept_key, :denominator_concept_key, :default_time_grain,
                :scope_type, :scope_value
            )
            ON CONFLICT (
                profile_id, metric_key, scope_type, (COALESCE(scope_value, ''))
            )
            DO UPDATE SET
                concept_id=EXCLUDED.concept_id,
                display_name=EXCLUDED.display_name,
                description=EXCLUDED.description,
                formula_expression=EXCLUDED.formula_expression,
                aggregation_type=EXCLUDED.aggregation_type,
                unit_type=EXCLUDED.unit_type,
                format_pattern=EXCLUDED.format_pattern,
                numerator_concept_key=EXCLUDED.numerator_concept_key,
                denominator_concept_key=EXCLUDED.denominator_concept_key,
                default_time_grain=EXCLUDED.default_time_grain,
                semantic_version=semantic_metrics.semantic_version+1,
                status='active',
                updated_at=now()
            """
        ),
        {**body.model_dump(), "pid": pid, "concept_id": concept_id},
    )


@router.post("/metrics")
def upsert_metric(
    body: MetricIn,
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
    db: Session = Depends(get_db),
):
    _upsert_metric(db, body)
    db.commit()
    log_event(
        db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        action="semantic.metric_saved",
        details={"metric_key": body.metric_key},
    )
    return {"status": "ok", "metric_key": body.metric_key}


def _upsert_dimension(db: Session, body: DimensionIn) -> None:
    pid = _profile_id(db)
    concept_id = _concept_id(db, pid, body.concept_key)
    db.execute(
        text(
            """
            INSERT INTO semantic_dimensions(
                profile_id, concept_id, dimension_key, display_name,
                description, data_category, scope_type, scope_value
            )
            VALUES (
                :pid, :concept_id, :dimension_key, :display_name,
                :description, :data_category, :scope_type, :scope_value
            )
            ON CONFLICT (
                profile_id, dimension_key, scope_type, (COALESCE(scope_value, ''))
            )
            DO UPDATE SET
                concept_id=EXCLUDED.concept_id,
                display_name=EXCLUDED.display_name,
                description=EXCLUDED.description,
                data_category=EXCLUDED.data_category,
                semantic_version=semantic_dimensions.semantic_version+1,
                status='active',
                updated_at=now()
            """
        ),
        {**body.model_dump(), "pid": pid, "concept_id": concept_id},
    )


@router.post("/dimensions")
def upsert_dimension(
    body: DimensionIn,
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
    db: Session = Depends(get_db),
):
    _upsert_dimension(db, body)
    db.commit()
    log_event(
        db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        action="semantic.dimension_saved",
        details={"dimension_key": body.dimension_key},
    )
    return {"status": "ok", "dimension_key": body.dimension_key}


def _upsert_compatibility(db: Session, body: CompatibilityIn) -> None:
    pid = _profile_id(db)
    metric_id = _metric_id(db, pid, body.metric_key)
    dimension_id = _dimension_id(db, pid, body.dimension_key)
    db.execute(
        text(
            """
            INSERT INTO semantic_compatibility(
                profile_id, metric_id, dimension_id,
                is_allowed, requires_review, reason
            )
            VALUES (
                :pid, :metric_id, :dimension_id,
                :is_allowed, :requires_review, :reason
            )
            ON CONFLICT (profile_id, metric_id, dimension_id)
            DO UPDATE SET
                is_allowed=EXCLUDED.is_allowed,
                requires_review=EXCLUDED.requires_review,
                reason=EXCLUDED.reason
            """
        ),
        {
            **body.model_dump(), "pid": pid,
            "metric_id": metric_id, "dimension_id": dimension_id,
        },
    )


@router.post("/compatibility")
def upsert_compatibility(
    body: CompatibilityIn,
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
    db: Session = Depends(get_db),
):
    _upsert_compatibility(db, body)
    db.commit()
    log_event(
        db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        action="semantic.compatibility_saved",
        details=body.model_dump(),
    )
    return {"status": "ok"}


@router.post("/import")
def import_model(
    body: ImportModelIn,
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
    db: Session = Depends(get_db),
):
    """Bulk import a tenant semantic pack.

    This is intentionally generic. A semantic pack can be produced by an
    onboarding workflow, human analyst, future metadata assistant, or migration
    process. The Python core does not know which domain the pack belongs to.
    """
    try:
        if body.profile:
            allowed = {
                "domain", "subdomain", "country_code", "locale",
                "currency_code", "timezone_name", "regulatory_profile",
            }
            values = {k: body.profile.get(k) for k in allowed}
            pid = _profile_id(db)
            db.execute(
                text(
                    """
                    UPDATE semantic_profiles SET
                        domain=:domain, subdomain=:subdomain,
                        country_code=:country_code, locale=:locale,
                        currency_code=:currency_code, timezone_name=:timezone_name,
                        regulatory_profile=:regulatory_profile,
                        version=version+1, updated_at=now()
                    WHERE id=:pid
                    """
                ),
                {**values, "pid": pid},
            )

        for item in body.concepts:
            _upsert_concept(db, item)
        for item in body.terms:
            _upsert_term(db, item)
        for item in body.metrics:
            _upsert_metric(db, item)
        for item in body.dimensions:
            _upsert_dimension(db, item)
        for item in body.compatibility:
            _upsert_compatibility(db, item)

        db.commit()
    except Exception:
        db.rollback()
        raise

    log_event(
        db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        action="semantic.model_imported",
        details={
            "concepts": len(body.concepts), "terms": len(body.terms),
            "metrics": len(body.metrics), "dimensions": len(body.dimensions),
            "compatibility": len(body.compatibility),
        },
    )
    return {
        "status": "ok",
        "counts": {
            "concepts": len(body.concepts),
            "terms": len(body.terms),
            "metrics": len(body.metrics),
            "dimensions": len(body.dimensions),
            "compatibility": len(body.compatibility),
        },
    }
