"""Automatic metric + dimension matching for the tenant semantic model.

Safe rules only:
1. Metric and dimension bound to the same governed dataset -> allowed.
2. Their governed datasets have a direct approved metadata relationship:
   - confidence >= 0.90 -> allowed
   - lower confidence -> requires review
3. No clear relationship -> do not create an allow rule.

Absence of a compatibility row remains BLOCKED by semantic_control.py.
Existing/manual compatibility rows are never overwritten.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.semantic_control import get_active_profile


def _bound_tables(db: Session, profile_id: str, concept_id: str) -> set[str]:
    rows = db.execute(
        text(
            """
            SELECT DISTINCT COALESCE(
                sb.metadata_table_id,
                mc.table_id
            ) AS table_id
            FROM semantic_bindings sb
            LEFT JOIN metadata_columns mc
              ON mc.id=sb.metadata_column_id
            WHERE sb.profile_id=:profile_id
              AND sb.concept_id=:concept_id
              AND sb.approved=true
              AND (
                sb.metadata_table_id IS NOT NULL
                OR sb.metadata_column_id IS NOT NULL
              )
            """
        ),
        {"profile_id": profile_id, "concept_id": concept_id},
    ).scalars().all()
    return {str(x) for x in rows if x}


def _direct_relationship(
    db: Session,
    metric_tables: set[str],
    dimension_tables: set[str],
) -> dict[str, Any] | None:
    if not metric_tables or not dimension_tables:
        return None

    for mt in metric_tables:
        for dt in dimension_tables:
            row = db.execute(
                text(
                    """
                    SELECT confidence
                    FROM metadata_relationships
                    WHERE (
                        from_table_id=:metric_table
                        AND to_table_id=:dimension_table
                    )
                    OR (
                        from_table_id=:dimension_table
                        AND to_table_id=:metric_table
                    )
                    ORDER BY confidence DESC
                    LIMIT 1
                    """
                ),
                {
                    "metric_table": mt,
                    "dimension_table": dt,
                },
            ).mappings().first()
            if row:
                return {
                    "metric_table": mt,
                    "dimension_table": dt,
                    "confidence": float(row["confidence"] or 0),
                }
    return None


def rebuild_auto_compatibility(
    db: Session,
    *,
    profile_name: str = "default",
) -> dict[str, int]:
    """Create only safe missing compatibility rows.

    Manual/existing rows are kept untouched.
    """
    profile = get_active_profile(db, profile_name)

    metrics = db.execute(
        text(
            """
            SELECT id, concept_id, metric_key, display_name
            FROM semantic_metrics
            WHERE profile_id=:profile_id
              AND status='active'
            ORDER BY display_name
            """
        ),
        {"profile_id": profile.id},
    ).mappings().all()

    dimensions = db.execute(
        text(
            """
            SELECT id, concept_id, dimension_key, display_name
            FROM semantic_dimensions
            WHERE profile_id=:profile_id
              AND status='active'
            ORDER BY display_name
            """
        ),
        {"profile_id": profile.id},
    ).mappings().all()

    created_allowed = 0
    created_review = 0
    skipped_existing = 0
    blocked_unknown = 0

    metric_table_cache: dict[str, set[str]] = {}
    dimension_table_cache: dict[str, set[str]] = {}

    for metric in metrics:
        metric_tables = metric_table_cache.setdefault(
            str(metric["concept_id"]),
            _bound_tables(db, profile.id, str(metric["concept_id"])),
        )

        for dimension in dimensions:
            existing = db.execute(
                text(
                    """
                    SELECT 1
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
            ).scalar()
            if existing:
                skipped_existing += 1
                continue

            dimension_tables = dimension_table_cache.setdefault(
                str(dimension["concept_id"]),
                _bound_tables(db, profile.id, str(dimension["concept_id"])),
            )

            if not metric_tables or not dimension_tables:
                blocked_unknown += 1
                continue

            same_tables = metric_tables & dimension_tables
            if same_tables:
                db.execute(
                    text(
                        """
                        INSERT INTO semantic_compatibility(
                            profile_id, metric_id, dimension_id,
                            is_allowed, requires_review, reason
                        )
                        VALUES(
                            :profile_id, :metric_id, :dimension_id,
                            true, false,
                            'Automatically approved: measure and group are available in the same governed dataset.'
                        )
                        ON CONFLICT (profile_id, metric_id, dimension_id) DO NOTHING
                        """
                    ),
                    {
                        "profile_id": profile.id,
                        "metric_id": metric["id"],
                        "dimension_id": dimension["id"],
                    },
                )
                created_allowed += 1
                continue

            relationship = _direct_relationship(db, metric_tables, dimension_tables)
            if relationship:
                confidence = relationship["confidence"]
                requires_review = confidence < 0.90
                reason = (
                    "Automatically approved: governed datasets have a clear relationship."
                    if not requires_review
                    else "Possible match found between governed datasets. Please review before using."
                )
                db.execute(
                    text(
                        """
                        INSERT INTO semantic_compatibility(
                            profile_id, metric_id, dimension_id,
                            is_allowed, requires_review, reason
                        )
                        VALUES(
                            :profile_id, :metric_id, :dimension_id,
                            true, :requires_review, :reason
                        )
                        ON CONFLICT (profile_id, metric_id, dimension_id) DO NOTHING
                        """
                    ),
                    {
                        "profile_id": profile.id,
                        "metric_id": metric["id"],
                        "dimension_id": dimension["id"],
                        "requires_review": requires_review,
                        "reason": reason,
                    },
                )
                if requires_review:
                    created_review += 1
                else:
                    created_allowed += 1
                continue

            # No safe proof = no allow row.
            blocked_unknown += 1

    db.commit()

    return {
        "metrics": len(metrics),
        "dimensions": len(dimensions),
        "auto_allowed": created_allowed,
        "needs_review": created_review,
        "already_configured": skipped_existing,
        "not_matched": blocked_unknown,
    }


def list_metric_dimension_matches(
    db: Session,
    *,
    profile_name: str = "default",
) -> list[dict[str, Any]]:
    profile = get_active_profile(db, profile_name)

    rows = db.execute(
        text(
            """
            SELECT
                sm.display_name AS metric,
                sd.display_name AS dimension,
                sc.is_allowed,
                sc.requires_review,
                sc.reason
            FROM semantic_compatibility sc
            JOIN semantic_metrics sm ON sm.id=sc.metric_id
            JOIN semantic_dimensions sd ON sd.id=sc.dimension_id
            WHERE sc.profile_id=:profile_id
              AND sm.status='active'
              AND sd.status='active'
            ORDER BY sm.display_name, sd.display_name
            """
        ),
        {"profile_id": profile.id},
    ).mappings().all()

    return [dict(x) for x in rows]
