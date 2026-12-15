"""Conservative automatic KPI discovery.

This service works only with approved business metrics. It does not read physical
table or column names and does not use raw data.

Important: discovered KPIs are suggestions only. They are never auto-approved.

The engine intentionally keeps the list small. It only proposes a percentage KPI
when:
- numerator and denominator are approved base metrics,
- both have the same unit type,
- they can be safely analyzed through at least one common approved dimension,
- the denominator looks like a business base/total,
- the numerator looks like a part/cost/result of that base.

Tenant admins can approve, reject, or later edit the suggestion.
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.semantic_control import get_active_profile


_DENOMINATOR_WORDS = {
    "total", "premium", "revenue", "sales", "exposure", "balance",
    "applications", "orders", "visits", "accounts", "loans",
    "policies", "customers", "users", "transactions", "volume",
}

_NUMERATOR_WORDS = {
    "loss", "claim", "cost", "expense", "profit", "approved",
    "rejected", "failed", "completed", "converted", "delinquent",
    "default", "charge", "refund", "return",
}

_SKIP_WORDS = {
    "ratio", "rate", "percent", "percentage", "margin", "share",
}


def _norm(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()


def _key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", _norm(value)).strip("_")[:120]


def _words(value: str) -> set[str]:
    return set(_norm(value).split())


def _common_allowed_dimensions(db: Session, profile_id: str, metric_a: str, metric_b: str) -> int:
    count = db.execute(
        text(
            """
            SELECT count(*)
            FROM semantic_compatibility a
            JOIN semantic_compatibility b
              ON b.profile_id=a.profile_id
             AND b.dimension_id=a.dimension_id
            WHERE a.profile_id=:profile_id
              AND a.metric_id=:metric_a
              AND b.metric_id=:metric_b
              AND a.is_allowed=true
              AND b.is_allowed=true
              AND a.requires_review=false
              AND b.requires_review=false
            """
        ),
        {
            "profile_id": profile_id,
            "metric_a": metric_a,
            "metric_b": metric_b,
        },
    ).scalar() or 0
    return int(count)


def discover_kpi_suggestions(db: Session, limit: int = 20) -> dict[str, int]:
    profile = get_active_profile(db)

    metrics = db.execute(
        text(
            """
            SELECT id, concept_id, metric_key, display_name, description,
                   aggregation_type, unit_type
            FROM semantic_metrics
            WHERE profile_id=:profile_id
              AND status='active'
              AND COALESCE(aggregation_type,'') NOT IN ('ratio','derived','custom')
            ORDER BY display_name
            """
        ),
        {"profile_id": profile.id},
    ).mappings().all()

    created = 0
    checked = 0

    for numerator in metrics:
        if created >= limit:
            break

        n_words = _words(str(numerator["display_name"]))
        if n_words & _SKIP_WORDS:
            continue
        if not (n_words & _NUMERATOR_WORDS):
            continue

        for denominator in metrics:
            if created >= limit:
                break
            if numerator["id"] == denominator["id"]:
                continue

            d_words = _words(str(denominator["display_name"]))
            if d_words & _SKIP_WORDS:
                continue
            if not (d_words & _DENOMINATOR_WORDS):
                continue

            # Require compatible units. Do not suggest money/count mixing.
            n_unit = str(numerator["unit_type"] or "").lower()
            d_unit = str(denominator["unit_type"] or "").lower()
            if not n_unit or not d_unit or n_unit != d_unit:
                continue

            common_dims = _common_allowed_dimensions(
                db,
                profile.id,
                str(numerator["id"]),
                str(denominator["id"]),
            )
            if common_dims < 1:
                continue

            checked += 1

            n_name = str(numerator["display_name"])
            d_name = str(denominator["display_name"])

            # Keep wording plain. Admin can rename before/after approval later.
            display_name = f"{n_name} as % of {d_name}"
            kpi_key = _key(display_name)
            formula_expression = (
                f"({numerator['metric_key']} / NULLIF({denominator['metric_key']}, 0)) * 100"
            )

            # Conservative confidence: this is still only a suggestion.
            confidence = min(0.88, 0.72 + (common_dims * 0.03))

            inserted = db.execute(
                text(
                    """
                    INSERT INTO semantic_kpi_suggestions(
                        profile_id, kpi_key, display_name, description,
                        numerator_metric_id, denominator_metric_id,
                        formula_type, formula_expression,
                        confidence, reason
                    )
                    VALUES(
                        :profile_id, :kpi_key, :display_name, :description,
                        :numerator_metric_id, :denominator_metric_id,
                        'percentage', :formula_expression,
                        :confidence, :reason
                    )
                    ON CONFLICT(
                        profile_id, kpi_key, numerator_metric_id, denominator_metric_id
                    )
                    DO NOTHING
                    RETURNING id
                    """
                ),
                {
                    "profile_id": profile.id,
                    "kpi_key": kpi_key,
                    "display_name": display_name,
                    "description": (
                        f"Suggested calculated measure comparing {n_name} with {d_name}."
                    ),
                    "numerator_metric_id": numerator["id"],
                    "denominator_metric_id": denominator["id"],
                    "formula_expression": formula_expression,
                    "confidence": confidence,
                    "reason": (
                        f"Both measures use the same unit and share "
                        f"{common_dims} safe group(s)."
                    ),
                },
            ).scalar()

            if inserted:
                created += 1

    db.commit()

    pending = db.execute(
        text(
            """
            SELECT count(*)
            FROM semantic_kpi_suggestions
            WHERE profile_id=:profile_id AND status='pending'
            """
        ),
        {"profile_id": profile.id},
    ).scalar() or 0

    return {
        "metrics_checked": checked,
        "new_suggestions": created,
        "pending": int(pending),
    }


def list_kpi_suggestions(db: Session) -> list[dict[str, Any]]:
    profile = get_active_profile(db)
    rows = db.execute(
        text(
            """
            SELECT
                s.id,
                s.kpi_key,
                s.display_name,
                s.description,
                s.formula_type,
                s.formula_expression,
                s.confidence,
                s.reason,
                s.status,
                n.display_name AS numerator_name,
                d.display_name AS denominator_name
            FROM semantic_kpi_suggestions s
            JOIN semantic_metrics n ON n.id=s.numerator_metric_id
            JOIN semantic_metrics d ON d.id=s.denominator_metric_id
            WHERE s.profile_id=:profile_id
            ORDER BY
              CASE s.status WHEN 'pending' THEN 0 WHEN 'approved' THEN 1 ELSE 2 END,
              s.confidence DESC,
              s.display_name
            """
        ),
        {"profile_id": profile.id},
    ).mappings().all()
    return [dict(x) for x in rows]


def approve_kpi_suggestion(
    db: Session,
    suggestion_id: str,
) -> dict[str, Any]:
    profile = get_active_profile(db)

    row = db.execute(
        text(
            """
            SELECT s.*, n.concept_id AS numerator_concept_id,
                   d.concept_id AS denominator_concept_id,
                   n.metric_key AS numerator_key,
                   d.metric_key AS denominator_key
            FROM semantic_kpi_suggestions s
            JOIN semantic_metrics n ON n.id=s.numerator_metric_id
            JOIN semantic_metrics d ON d.id=s.denominator_metric_id
            WHERE s.id=:id AND s.profile_id=:profile_id
            """
        ),
        {"id": suggestion_id, "profile_id": profile.id},
    ).mappings().first()
    if not row:
        raise ValueError("Calculated measure suggestion not found.")

    if row["status"] == "approved" and row["approved_metric_id"]:
        return {
            "status": "ok",
            "metric_id": str(row["approved_metric_id"]),
            "display_name": row["display_name"],
        }

    concept_id = db.execute(
        text(
            """
            SELECT id
            FROM semantic_concepts
            WHERE profile_id=:profile_id
              AND concept_key=:key
              AND status='active'
            ORDER BY semantic_version DESC
            LIMIT 1
            """
        ),
        {"profile_id": profile.id, "key": row["kpi_key"]},
    ).scalar()

    if not concept_id:
        concept_id = db.execute(
            text(
                """
                INSERT INTO semantic_concepts(
                    profile_id, concept_key, display_name, concept_type,
                    description, scope_type
                )
                VALUES(
                    :profile_id, :key, :name, 'metric',
                    :description, 'tenant'
                )
                RETURNING id
                """
            ),
            {
                "profile_id": profile.id,
                "key": row["kpi_key"],
                "name": row["display_name"],
                "description": row["description"],
            },
        ).scalar()

    metric_id = db.execute(
        text(
            """
            INSERT INTO semantic_metrics(
                profile_id, concept_id, metric_key, display_name,
                description, formula_expression, aggregation_type,
                unit_type, numerator_concept_key, denominator_concept_key,
                scope_type, status
            )
            VALUES(
                :profile_id, :concept_id, :key, :name,
                :description, :formula, 'ratio',
                'percent', :numerator_key, :denominator_key,
                'tenant', 'active'
            )
            ON CONFLICT DO NOTHING
            RETURNING id
            """
        ),
        {
            "profile_id": profile.id,
            "concept_id": concept_id,
            "key": row["kpi_key"],
            "name": row["display_name"],
            "description": row["description"],
            "formula": row["formula_expression"],
            "numerator_key": row["numerator_key"],
            "denominator_key": row["denominator_key"],
        },
    ).scalar()

    if not metric_id:
        metric_id = db.execute(
            text(
                """
                SELECT id FROM semantic_metrics
                WHERE profile_id=:profile_id
                  AND metric_key=:key
                  AND status='active'
                ORDER BY semantic_version DESC
                LIMIT 1
                """
            ),
            {"profile_id": profile.id, "key": row["kpi_key"]},
        ).scalar()

    db.execute(
        text(
            """
            UPDATE semantic_kpi_suggestions
            SET status='approved',
                approved_metric_id=:metric_id,
                updated_at=now()
            WHERE id=:id
            """
        ),
        {"id": suggestion_id, "metric_id": metric_id},
    )
    db.commit()

    return {
        "status": "ok",
        "metric_id": str(metric_id),
        "display_name": row["display_name"],
    }


def reject_kpi_suggestion(db: Session, suggestion_id: str) -> None:
    profile = get_active_profile(db)
    updated = db.execute(
        text(
            """
            UPDATE semantic_kpi_suggestions
            SET status='rejected', updated_at=now()
            WHERE id=:id AND profile_id=:profile_id
            RETURNING id
            """
        ),
        {"id": suggestion_id, "profile_id": profile.id},
    ).scalar()
    if not updated:
        raise ValueError("Calculated measure suggestion not found.")
    db.commit()


# Insurance proposal extension: candidate-only, never auto-published.
TEMPLATES = (
    ("claim_frequency", "Claim frequency", ("claim_count", "earned_exposure"), "Qualifying claim count / earned exposure", "Confirm claim population, period, exposure units and join grain."),
    ("claim_severity", "Average claim severity", ("incurred_amount", "claim_count"), "Incurred claims amount / qualifying claim count", "Confirm incurred valuation basis and qualifying claim statuses."),
    ("loss_ratio", "Loss ratio", ("incurred_loss", "earned_premium"), "Incurred losses / earned premium", "Confirm accounting period, losses and premium valuation basis."),
    ("settlement_rate", "Claim settlement rate", ("settled_claims", "eligible_claims"), "Settled claims / eligible claims", "Confirm eligible population and settlement statuses."),
)
ALIASES = {
    "claim_count": ("claim_count", "claims_count", "number_of_claims"),
    "earned_exposure": ("earned_exposure", "exposure_earned"),
    "incurred_amount": ("incurred_amount", "incurred_loss_amount", "total_incurred"),
    "incurred_loss": ("incurred_loss", "incurred_losses", "incurred_amount"),
    "earned_premium": ("earned_premium", "premium_earned"),
    "settled_claims": ("settled_claims", "settled_claim_count"),
    "eligible_claims": ("eligible_claims", "eligible_claim_count"),
}

def propose_insurance_kpis(db: Session) -> list[dict]:
    # Only tenant-local recorded metadata. Never sample rows or transmit physical names to a model.
    rows = db.execute(text("""
        SELECT ms.id AS source_id, ms.catalog_name, ms.schema_name,
               mt.physical_name AS table_name, mc.physical_name AS column_name
        FROM metadata_sources ms
        JOIN metadata_tables mt ON mt.source_id=ms.id
        JOIN metadata_columns mc ON mc.table_id=mt.id AND mc.source_id=ms.id
        WHERE ms.status='ready' AND ms.platform='databricks'
        ORDER BY ms.updated_at DESC
    """)).mappings().all()
    by_field = {}
    for r in rows:
        k = re.sub(r'[^a-z0-9]+', '_', (r['column_name'] or '').lower()).strip('_')
        by_field.setdefault(k, []).append({"source_id":str(r['source_id']),"catalog":r['catalog_name'],"schema":r['schema_name'],"table":r['table_name'],"column":r['column_name']})
    proposals=[]
    for key,name,requirements,formula,caution in TEMPLATES:
        matches={req: next((r for alias in ALIASES[req] for r in by_field.get(alias, [])), None) for req in requirements}
        if not all(matches.values()):
            continue
        proposals.append({"key":key,"name":name,"formula_description":formula,"candidate_fields":matches,
                          "review_warning":caution,"status":"suggested","confidence":"unverified",
                          "publishable":False})
    return proposals
