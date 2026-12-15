"""Semantic reaction to source schema changes.

This does NOT automatically change approved business meaning.
It only:
- creates suggestions for newly discovered safe metadata,
- refreshes measure/group matching,
- refreshes calculated KPI suggestions,
- reports approved concepts that no longer have a data connection.

Removed/changed source fields therefore fail safely instead of silently pointing
to a different field.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.semantic_control import get_active_profile
from app.services.semantic_learning import scan_metadata_suggestions
from app.services.semantic_compatibility_auto import rebuild_auto_compatibility
from app.services.kpi_discovery import discover_kpi_suggestions


def semantic_schema_health(db: Session) -> dict[str, Any]:
    profile = get_active_profile(db)

    orphaned = db.execute(
        text(
            """
            SELECT
                sc.id,
                sc.concept_key,
                sc.display_name,
                sc.concept_type
            FROM semantic_concepts sc
            WHERE sc.profile_id=:profile_id
              AND sc.status='active'
              AND EXISTS (
                  SELECT 1
                  FROM (
                      SELECT concept_id FROM semantic_metrics
                      WHERE profile_id=:profile_id AND status='active'
                      UNION
                      SELECT concept_id FROM semantic_dimensions
                      WHERE profile_id=:profile_id AND status='active'
                  ) x
                  WHERE x.concept_id=sc.id
              )
              AND NOT EXISTS (
                  SELECT 1
                  FROM semantic_bindings sb
                  WHERE sb.profile_id=:profile_id
                    AND sb.concept_id=sc.id
                    AND sb.approved=true
              )
            ORDER BY sc.display_name
            LIMIT 100
            """
        ),
        {"profile_id": profile.id},
    ).mappings().all()

    pending_business = db.execute(
        text(
            """
            SELECT count(*)
            FROM semantic_onboarding_suggestions
            WHERE profile_id=:profile_id AND status='pending'
            """
        ),
        {"profile_id": profile.id},
    ).scalar() or 0

    pending_kpis = db.execute(
        text(
            """
            SELECT count(*)
            FROM semantic_kpi_suggestions
            WHERE profile_id=:profile_id AND status='pending'
            """
        ),
        {"profile_id": profile.id},
    ).scalar() or 0

    sources = db.execute(
        text(
            """
            SELECT source_key, platform, metadata_version, status,
                   last_scanned_at, table_count, column_count
            FROM (
                SELECT
                    ms.source_key,
                    ms.platform,
                    ms.metadata_version,
                    ms.status,
                    ms.last_scanned_at,
                    (
                        SELECT count(*)
                        FROM metadata_tables mt
                        WHERE mt.source_id=ms.id
                    ) AS table_count,
                    (
                        SELECT count(*)
                        FROM metadata_columns mc
                        WHERE mc.source_id=ms.id
                    ) AS column_count,
                    row_number() OVER (
                        PARTITION BY ms.source_key
                        ORDER BY ms.updated_at DESC
                    ) AS rn
                FROM metadata_sources ms
            ) s
            WHERE rn=1
            ORDER BY source_key
            """
        )
    ).mappings().all()

    return {
        "status": "needs_attention" if orphaned else "healthy",
        "orphaned_count": len(orphaned),
        "orphaned_items": [dict(x) for x in orphaned],
        "pending_business_suggestions": int(pending_business),
        "pending_kpi_suggestions": int(pending_kpis),
        "sources": [dict(x) for x in sources],
    }


def refresh_semantics_after_schema_change(
    db: Session,
    *,
    approved_by: str | None = None,
) -> dict[str, Any]:
    """Run safe semantic refresh after metadata has changed."""
    suggestion_result = scan_metadata_suggestions(db, approved_by=approved_by)

    try:
        compatibility = rebuild_auto_compatibility(db)
    except Exception as exc:
        compatibility = {"status": "skipped", "reason": str(exc)[:200]}

    try:
        kpis = discover_kpi_suggestions(db)
    except Exception as exc:
        kpis = {"status": "skipped", "reason": str(exc)[:200]}

    health = semantic_schema_health(db)

    return {
        "business_dictionary": suggestion_result,
        "measure_group_matches": compatibility,
        "calculated_measures": kpis,
        "health": health,
    }
