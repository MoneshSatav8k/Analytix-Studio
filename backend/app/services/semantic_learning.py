"""Automated semantic onboarding and tenant-local self-learning dictionary.

Design goals:
- Plain English business names.
- No domain hard-coding in the core.
- No physical database names sent to an external LLM.
- Automatic suggestions come from the tenant's already-safe metadata registry.
- Learning is tenant-specific.
- New names are learned cautiously: suggested first, then learned/approved.
"""
from __future__ import annotations

from difflib import SequenceMatcher
import re
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.semantic_control import get_active_profile, normalize_term


_STOPWORDS = {
    "show","give","get","find","tell","me","the","a","an","of","for","by","in",
    "on","with","and","or","to","from","all","this","that","please","what","how",
    "is","are","was","were","do","does","did","my","our","your","their","at",
}


_TECHNICAL_WORDS = {
    "created_at","updated_at","deleted_at","load_timestamp","loaded_at",
    "etl_run_id","batch_id","row_number","row_num","record_hash","hash_key",
    "checksum","ingestion_time","ingested_at","source_file","file_name",
    "created_by","updated_by","system_id","technical_id","audit_id"
}

_AMBIGUOUS_WORDS = {
    "loss","exposure","reserve","value","amount","rate","ratio","status",
    "type","class","score","balance"
}


def _is_technical_noise(name: str) -> bool:
    n = _key(name)
    if n in _TECHNICAL_WORDS:
        return True
    if n.startswith(("etl_","sys_","tmp_","stg_","raw_","audit_")):
        return True
    if n.endswith(("_hash","_checksum","_rownum","_row_number")):
        return True
    return False


def _is_ambiguous_name(name: str) -> bool:
    words = set(normalize_term(name).split())
    return bool(words & _AMBIGUOUS_WORDS)


def _key(value: str) -> str:
    value = normalize_term(value)
    value = re.sub(r"[^a-z0-9]+", "_", value).strip("_")
    return value[:120] or "business_item"


def _title(value: str) -> str:
    text_value = re.sub(r"[_\-]+", " ", value or "")
    text_value = re.sub(r"\s+", " ", text_value).strip()
    return " ".join(
        w.upper() if w.lower() in {"id","npl","kpi","api","usd","inr","gbp"}
        else w.capitalize()
        for w in text_value.split()
    )


def _guess_aggregation(name: str, data_type: str, semantic_type: str) -> str | None:
    n = normalize_term(name)
    if semantic_type != "metric":
        return None
    if any(x in n for x in ("ratio","rate","percentage","percent","pct","average","avg")):
        return "avg"
    if any(x in n for x in ("count","number","qty","quantity")):
        return "sum"
    return "sum"


def _guess_unit(name: str) -> str | None:
    n = normalize_term(name)
    if any(x in n for x in ("ratio","rate","percentage","percent","pct")):
        return "percent"
    if any(x in n for x in ("amount","balance","premium","revenue","sales","cost","loss","claim")):
        return "currency"
    if any(x in n for x in ("count","number","qty","quantity")):
        return "count"
    return None


def _synonym_variants(name: str) -> list[str]:
    base = normalize_term(name)
    variants: set[str] = {base}

    words = base.split()
    if len(words) > 1:
        # A common business-friendly short form: "Product Name" -> "product".
        if words[-1] in {"name","amount","value","number","count"} and len(words) > 1:
            variants.add(" ".join(words[:-1]))

        acronym = "".join(w[0] for w in words if w and w not in _STOPWORDS)
        if 2 <= len(acronym) <= 6:
            variants.add(acronym)

    replacements = {
        "percentage": "%",
        "percent": "%",
        "number": "count",
        "customer": "client",
    }
    for old, new in replacements.items():
        if old in base:
            variants.add(base.replace(old, new))

    return sorted(v for v in variants if v and len(v) >= 2)


def scan_metadata_suggestions(db: Session, approved_by: str | None = None) -> dict[str, Any]:
    """Build a small, useful review list instead of sending every field to review.

    Rules:
    - Technical/system fields are ignored.
    - Table names are not turned into business concepts automatically.
    - Metadata that was already approved is promoted automatically.
    - Unapproved simple fields become normal suggestions.
    - Ambiguous names stay for human review.
    """
    profile = get_active_profile(db)

    columns = db.execute(
        text(
            """
            SELECT id, semantic_name, description, data_type, semantic_type,
                   is_aggregatable, approved
            FROM metadata_columns
            ORDER BY semantic_name
            """
        )
    ).mappings().all()

    import json

    scanned = 0
    skipped = 0
    auto_candidates: list[str] = []

    for row in columns:
        raw_name = str(row["semantic_name"] or "Business Field")

        if _is_technical_noise(raw_name):
            skipped += 1
            continue

        semantic_type = str(row["semantic_type"] or "dimension")
        suggestion_type = semantic_type if semantic_type in {
            "metric","dimension","date","identifier","boolean"
        } else "other"

        business_name = _title(raw_name)
        internal_key = _key(business_name)
        ambiguous = _is_ambiguous_name(business_name)

        if bool(row["approved"]) and not ambiguous:
            confidence = 0.97
            auto_approve = True
        elif suggestion_type in {"date","identifier","boolean"} and not ambiguous:
            confidence = 0.92
            auto_approve = False
        elif suggestion_type == "dimension" and not ambiguous:
            confidence = 0.86
            auto_approve = False
        else:
            confidence = 0.72 if not ambiguous else 0.60
            auto_approve = False

        config = {
            "aggregation": _guess_aggregation(
                business_name,
                str(row["data_type"] or ""),
                semantic_type,
            ),
            "unit": _guess_unit(business_name),
            "other_names": _synonym_variants(business_name),
            "source_kind": "safe_metadata",
            "auto_approve": auto_approve,
            "ambiguous": ambiguous,
        }

        suggestion_id = db.execute(
            text(
                """
                INSERT INTO semantic_onboarding_suggestions(
                    profile_id, source_type, source_id, suggestion_type,
                    business_name, internal_key, description,
                    suggested_config, confidence
                )
                VALUES (
                    :profile_id, 'metadata_column', :source_id, :suggestion_type,
                    :business_name, :internal_key, :description,
                    CAST(:config AS jsonb), :confidence
                )
                ON CONFLICT (profile_id, source_type, source_id, suggestion_type)
                DO UPDATE SET
                    business_name=EXCLUDED.business_name,
                    internal_key=EXCLUDED.internal_key,
                    description=EXCLUDED.description,
                    suggested_config=EXCLUDED.suggested_config,
                    confidence=GREATEST(
                        semantic_onboarding_suggestions.confidence,
                        EXCLUDED.confidence
                    ),
                    updated_at=now()
                RETURNING id
                """
            ),
            {
                "profile_id": profile.id,
                "source_id": row["id"],
                "suggestion_type": suggestion_type,
                "business_name": business_name,
                "internal_key": internal_key,
                "description": row["description"] or f"{business_name} used in business analysis.",
                "config": json.dumps(config),
                "confidence": confidence,
            },
        ).scalar()

        scanned += 1
        if auto_approve:
            auto_candidates.append(str(suggestion_id))

    db.commit()

    auto_approved = 0
    for suggestion_id in auto_candidates:
        current_status = db.execute(
            text("SELECT status FROM semantic_onboarding_suggestions WHERE id=:id"),
            {"id": suggestion_id},
        ).scalar()
        if current_status == "pending":
            try:
                approve_suggestion(db, suggestion_id, approved_by=approved_by)
                auto_approved += 1
            except Exception:
                db.rollback()

    pending = db.execute(
        text(
            """
            SELECT count(*)
            FROM semantic_onboarding_suggestions
            WHERE profile_id=:profile_id AND status='pending'
            """
        ),
        {"profile_id": profile.id},
    ).scalar() or 0

    return {
        "scanned": scanned,
        "auto_approved": auto_approved,
        "needs_review": int(pending),
        "skipped_technical": skipped,
    }


def bulk_approve_clear_suggestions(db: Session, limit: int = 200, approved_by: str | None = None) -> dict[str, int]:
    """Approve only clear, non-ambiguous pending suggestions in one action."""
    profile = get_active_profile(db)
    rows = db.execute(
        text(
            """
            SELECT id
            FROM semantic_onboarding_suggestions
            WHERE profile_id=:profile_id
              AND status='pending'
              AND confidence >= 0.85
              AND COALESCE((suggested_config->>'ambiguous')::boolean, false)=false
              AND suggestion_type IN ('dimension','date','identifier','boolean')
            ORDER BY confidence DESC, business_name
            LIMIT :limit
            """
        ),
        {"profile_id": profile.id, "limit": limit},
    ).scalars().all()

    approved = 0
    for sid in rows:
        try:
            approve_suggestion(db, str(sid), approved_by=approved_by)
            approved += 1
        except Exception:
            db.rollback()

    remaining = db.execute(
        text(
            """
            SELECT count(*)
            FROM semantic_onboarding_suggestions
            WHERE profile_id=:profile_id AND status='pending'
            """
        ),
        {"profile_id": profile.id},
    ).scalar() or 0

    return {"approved": approved, "remaining": int(remaining)}

def list_learning_overview(db: Session) -> dict[str, Any]:
    profile = get_active_profile(db)

    # Clean old Phase 8 rows that were generated from metadata abbreviations
    # but were never used by a person. They should not appear as "learning".
    db.execute(
        text(
            """
            DELETE FROM semantic_term_learning
            WHERE profile_id=:profile_id
              AND source='metadata'
              AND usage_count=0
              AND status='suggested'
            """
        ),
        {"profile_id": profile.id},
    )
    db.commit()
    suggestions = db.execute(
        text(
            """
            SELECT id, source_type, suggestion_type, business_name, internal_key,
                   description, suggested_config, confidence, status
            FROM semantic_onboarding_suggestions
            WHERE profile_id=:profile_id
            ORDER BY
              CASE status WHEN 'pending' THEN 0 WHEN 'approved' THEN 1 ELSE 2 END,
              confidence DESC, business_name
            LIMIT 300
            """
        ),
        {"profile_id": profile.id},
    ).mappings().all()

    dictionary = db.execute(
        text(
            """
            SELECT l.id, l.term, l.normalized_term, l.status, l.confidence,
                   l.usage_count, l.confirmed_count, l.source,
                   sc.concept_key, sc.display_name
            FROM semantic_term_learning l
            JOIN semantic_concepts sc ON sc.id=l.concept_id
            WHERE l.profile_id=:profile_id
              AND l.status <> 'rejected'
              AND (
                l.usage_count > 0
                OR l.status IN ('learned','approved')
              )
            ORDER BY
              CASE l.status
                WHEN 'suggested' THEN 0
                WHEN 'learned' THEN 1
                WHEN 'approved' THEN 2
                ELSE 3
              END,
              l.usage_count DESC, l.term
            LIMIT 300
            """
        ),
        {"profile_id": profile.id},
    ).mappings().all()

    approved_count = db.execute(
        text(
            """
            SELECT count(*)
            FROM semantic_onboarding_suggestions
            WHERE profile_id=:profile_id AND status='approved'
            """
        ),
        {"profile_id": profile.id},
    ).scalar() or 0

    binding_count = db.execute(
        text(
            """
            SELECT count(*)
            FROM semantic_bindings
            WHERE profile_id=:profile_id
              AND approved=true
            """
        ),
        {"profile_id": profile.id},
    ).scalar() or 0

    concept_choices = db.execute(
        text(
            """
            SELECT id, concept_key, display_name, concept_type
            FROM semantic_concepts
            WHERE profile_id=:profile_id
              AND status='active'
            ORDER BY display_name
            LIMIT 500
            """
        ),
        {"profile_id": profile.id},
    ).mappings().all()

    return {
        "profile": profile.__dict__,
        "suggestions": [dict(x) for x in suggestions],
        "dictionary": [dict(x) for x in dictionary],
        "concept_choices": [dict(x) for x in concept_choices],
        "approved_suggestions": int(approved_count),
        "approved_bindings": int(binding_count),
    }


def _upsert_primary_term(db: Session, profile_id: str, concept_id: str, term: str) -> None:
    normalized = normalize_term(term)
    exists = db.execute(
        text(
            """
            SELECT 1
            FROM semantic_terms
            WHERE profile_id=:profile_id
              AND concept_id=:concept_id
              AND normalized_term=:normalized
              AND language_code='en'
            LIMIT 1
            """
        ),
        {
            "profile_id": profile_id,
            "concept_id": concept_id,
            "normalized": normalized,
        },
    ).scalar()
    if not exists:
        db.execute(
            text(
                """
                INSERT INTO semantic_terms(
                    profile_id, concept_id, term, normalized_term,
                    language_code, priority, is_primary, scope_type
                )
                VALUES (
                    :profile_id, :concept_id, :term, :normalized,
                    'en', 100, true, 'tenant'
                )
                """
            ),
            {
                "profile_id": profile_id,
                "concept_id": concept_id,
                "term": term,
                "normalized": normalized,
            },
        )


def approve_suggestion(db: Session, suggestion_id: str, approved_by: str | None = None) -> dict[str, Any]:
    profile = get_active_profile(db)
    row = db.execute(
        text(
            """
            SELECT *
            FROM semantic_onboarding_suggestions
            WHERE id=:id AND profile_id=:profile_id
            """
        ),
        {"id": suggestion_id, "profile_id": profile.id},
    ).mappings().first()
    if not row:
        raise ValueError("Suggestion not found.")

    # Reuse an existing tenant concept when possible.
    concept = db.execute(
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
        {"profile_id": profile.id, "key": row["internal_key"]},
    ).mappings().first()

    concept_type = str(row["suggestion_type"])
    if concept_type in {"date","identifier","boolean","entity","other"}:
        semantic_concept_type = concept_type
    else:
        semantic_concept_type = concept_type

    if concept:
        concept_id = str(concept["id"])
    else:
        concept_id = str(
            db.execute(
                text(
                    """
                    INSERT INTO semantic_concepts(
                        profile_id, concept_key, display_name, concept_type,
                        description, scope_type
                    )
                    VALUES (
                        :profile_id, :key, :name, :type,
                        :description, 'tenant'
                    )
                    RETURNING id
                    """
                ),
                {
                    "profile_id": profile.id,
                    "key": row["internal_key"],
                    "name": row["business_name"],
                    "type": semantic_concept_type,
                    "description": row["description"],
                },
            ).scalar()
        )

    _upsert_primary_term(db, profile.id, concept_id, str(row["business_name"]))

    config = dict(row["suggested_config"] or {})
    if row["suggestion_type"] == "metric":
        exists = db.execute(
            text(
                """
                SELECT 1 FROM semantic_metrics
                WHERE profile_id=:profile_id AND metric_key=:key AND status='active'
                """
            ),
            {"profile_id": profile.id, "key": row["internal_key"]},
        ).scalar()
        if not exists:
            db.execute(
                text(
                    """
                    INSERT INTO semantic_metrics(
                        profile_id, concept_id, metric_key, display_name,
                        description, aggregation_type, unit_type, scope_type
                    )
                    VALUES (
                        :profile_id, :concept_id, :key, :name,
                        :description, :aggregation, :unit, 'tenant'
                    )
                    """
                ),
                {
                    "profile_id": profile.id,
                    "concept_id": concept_id,
                    "key": row["internal_key"],
                    "name": row["business_name"],
                    "description": row["description"],
                    "aggregation": config.get("aggregation"),
                    "unit": config.get("unit"),
                },
            )

    if row["suggestion_type"] in {"dimension","date"}:
        exists = db.execute(
            text(
                """
                SELECT 1 FROM semantic_dimensions
                WHERE profile_id=:profile_id AND dimension_key=:key AND status='active'
                """
            ),
            {"profile_id": profile.id, "key": row["internal_key"]},
        ).scalar()
        if not exists:
            db.execute(
                text(
                    """
                    INSERT INTO semantic_dimensions(
                        profile_id, concept_id, dimension_key, display_name,
                        description, data_category, scope_type
                    )
                    VALUES (
                        :profile_id, :concept_id, :key, :name,
                        :description, :category, 'tenant'
                    )
                    """
                ),
                {
                    "profile_id": profile.id,
                    "concept_id": concept_id,
                    "key": row["internal_key"],
                    "name": row["business_name"],
                    "description": row["description"],
                    "category": "date" if row["suggestion_type"] == "date" else "category",
                },
            )

    # Other-name suggestions stay attached to the business item only.
    # They are NOT treated as "learned" names until a real user actually
    # uses a new term in Ask AI.


    # Connect the approved business meaning back to the safe metadata item.
    # This is the important bridge:
    # Business Dictionary -> safe metadata -> governed query execution.
    metadata_table_id = None
    metadata_column_id = None
    if row["source_type"] == "metadata_table":
        metadata_table_id = str(row["source_id"])
    elif row["source_type"] == "metadata_column":
        metadata_column_id = str(row["source_id"])
        metadata_table_id = db.execute(
            text("SELECT table_id FROM metadata_columns WHERE id=:id"),
            {"id": row["source_id"]},
        ).scalar()
        metadata_table_id = str(metadata_table_id) if metadata_table_id else None

    if metadata_table_id or metadata_column_id:
        exists = db.execute(
            text(
                """
                SELECT id
                FROM semantic_bindings
                WHERE profile_id=:profile_id
                  AND concept_id=:concept_id
                  AND COALESCE(metadata_table_id::text,'') = COALESCE(:table_id,'')
                  AND COALESCE(metadata_column_id::text,'') = COALESCE(:column_id,'')
                  AND binding_role='primary'
                LIMIT 1
                """
            ),
            {
                "profile_id": profile.id,
                "concept_id": concept_id,
                "table_id": metadata_table_id,
                "column_id": metadata_column_id,
            },
        ).scalar()

        if not exists:
            db.execute(
                text(
                    """
                    INSERT INTO semantic_bindings(
                        profile_id,
                        concept_id,
                        metadata_table_id,
                        metadata_column_id,
                        binding_role,
                        confidence,
                        approved,
                        approved_by,
                        approved_at
                    )
                    VALUES (
                        :profile_id,
                        :concept_id,
                        :table_id,
                        :column_id,
                        'primary',
                        :confidence,
                        true,
                        :approved_by,
                        now()
                    )
                    """
                ),
                {
                    "profile_id": profile.id,
                    "concept_id": concept_id,
                    "table_id": metadata_table_id,
                    "column_id": metadata_column_id,
                    "confidence": float(row["confidence"] or 1.0),
                    "approved_by": approved_by,
                },
            )
        else:
            db.execute(
                text(
                    """
                    UPDATE semantic_bindings
                    SET approved=true,
                        confidence=GREATEST(confidence, :confidence),
                        approved_by=COALESCE(:approved_by, approved_by),
                        approved_at=COALESCE(approved_at, now())
                    WHERE id=:id
                    """
                ),
                {
                    "id": exists,
                    "confidence": float(row["confidence"] or 1.0),
                    "approved_by": approved_by,
                },
            )

    db.execute(
        text(
            """
            UPDATE semantic_onboarding_suggestions
            SET status='approved', approved_concept_id=:concept_id, updated_at=now()
            WHERE id=:id
            """
        ),
        {"id": suggestion_id, "concept_id": concept_id},
    )
    db.commit()
    return {
        "status": "ok",
        "concept_id": concept_id,
        "business_name": row["business_name"],
    }


def reject_suggestion(db: Session, suggestion_id: str) -> None:
    db.execute(
        text(
            """
            UPDATE semantic_onboarding_suggestions
            SET status='rejected', updated_at=now()
            WHERE id=:id
            """
        ),
        {"id": suggestion_id},
    )
    db.commit()


def set_learning_status(db: Session, learning_id: str, status: str) -> None:
    if status not in {"approved","rejected","learned"}:
        raise ValueError("Invalid learning status.")

    row = db.execute(
        text(
            """
            SELECT *
            FROM semantic_term_learning
            WHERE id=:id
            """
        ),
        {"id": learning_id},
    ).mappings().first()
    if not row:
        raise ValueError("Dictionary item not found.")

    db.execute(
        text(
            """
            UPDATE semantic_term_learning
            SET status=:status,
                confidence=CASE
                    WHEN :status='approved' THEN 1.0
                    WHEN :status='learned' THEN GREATEST(confidence,0.90)
                    ELSE confidence
                END,
                approved_at=CASE WHEN :status='approved' THEN now() ELSE approved_at END,
                updated_at=now()
            WHERE id=:id
            """
        ),
        {"id": learning_id, "status": status},
    )

    if status == "approved":
        _upsert_primary_term(
            db,
            str(row["profile_id"]),
            str(row["concept_id"]),
            str(row["term"]),
        )

    db.commit()


def _question_ngrams(question: str) -> list[str]:
    tokens = [x for x in normalize_term(question).split() if x and x not in _STOPWORDS]
    grams: set[str] = set()
    for size in (1,2,3,4):
        for i in range(0, len(tokens)-size+1):
            phrase = " ".join(tokens[i:i+size]).strip()
            if len(phrase) >= 3:
                grams.add(phrase)
    return sorted(grams, key=lambda x: (-len(x.split()), -len(x)))



def _acronym(value: str) -> str:
    words = [w for w in normalize_term(value).split() if w]
    if len(words) < 2:
        return ""
    return "".join(w[0] for w in words if w)


def _candidate_score(phrase: str, known_term: str) -> float:
    phrase_n = normalize_term(phrase)
    known_n = normalize_term(known_term)
    if not phrase_n or not known_n:
        return 0.0
    if phrase_n == known_n:
        return 1.0

    compact_phrase = phrase_n.replace(" ", "")
    acronym = _acronym(known_n)
    if acronym and compact_phrase == acronym and 2 <= len(compact_phrase) <= 8:
        return 0.98

    p_words = phrase_n.split()
    k_words = known_n.split()
    if len(p_words) == 1:
        p = p_words[0]
        for k in k_words:
            if len(p) >= 4 and k.startswith(p):
                return 0.94

    return SequenceMatcher(None, phrase_n, known_n).ratio()


def correct_learned_term(
    db: Session,
    learning_id: str,
    concept_id: str,
) -> dict[str, Any]:
    row = db.execute(
        text(
            """
            SELECT id, profile_id, term, concept_id
            FROM semantic_term_learning
            WHERE id=:id
            """
        ),
        {"id": learning_id},
    ).mappings().first()
    if not row:
        raise ValueError("Learned name not found.")

    concept = db.execute(
        text(
            """
            SELECT id, display_name
            FROM semantic_concepts
            WHERE id=:concept_id
              AND profile_id=:profile_id
              AND status='active'
            """
        ),
        {"concept_id": concept_id, "profile_id": row["profile_id"]},
    ).mappings().first()
    if not concept:
        raise ValueError("Business meaning not found.")

    db.execute(
        text(
            """
            UPDATE semantic_term_learning
            SET concept_id=:concept_id,
                status='approved',
                confidence=1.0,
                confirmed_count=confirmed_count+1,
                source='admin',
                approved_at=now(),
                last_seen_at=now(),
                updated_at=now()
            WHERE id=:id
            """
        ),
        {"id": learning_id, "concept_id": concept_id},
    )

    _upsert_primary_term(
        db,
        str(row["profile_id"]),
        str(concept_id),
        str(row["term"]),
    )
    db.commit()

    return {
        "status": "ok",
        "term": str(row["term"]),
        "display_name": str(concept["display_name"]),
        "concept_id": str(concept_id),
    }


def learn_from_question(db: Session, question: str) -> list[dict[str, Any]]:
    """Learn plausible alternate business names from real Ask AI wording."""
    profile = get_active_profile(db)

    known = db.execute(
        text(
            """
            SELECT sc.id AS concept_id, sc.display_name, sc.concept_key,
                   st.normalized_term
            FROM semantic_concepts sc
            LEFT JOIN semantic_terms st
              ON st.concept_id=sc.id
             AND st.profile_id=sc.profile_id
            WHERE sc.profile_id=:profile_id
              AND sc.status='active'
            """
        ),
        {"profile_id": profile.id},
    ).mappings().all()

    if not known:
        return []

    by_concept: dict[str, dict[str, Any]] = {}
    for row in known:
        cid = str(row["concept_id"])
        item = by_concept.setdefault(
            cid,
            {
                "concept_id": cid,
                "display_name": str(row["display_name"]),
                "known": {normalize_term(str(row["display_name"]))},
            },
        )
        if row["normalized_term"]:
            item["known"].add(normalize_term(str(row["normalized_term"])))

    found: list[dict[str, Any]] = []
    seen_phrases: set[str] = set()

    for phrase in _question_ngrams(question):
        phrase = normalize_term(phrase)
        if phrase in seen_phrases:
            continue
        seen_phrases.add(phrase)

        if any(phrase in item["known"] for item in by_concept.values()):
            continue

        compact = phrase.replace(" ", "")
        if not compact or compact.isdigit() or len(phrase) > 48:
            continue

        scored: list[tuple[float, dict[str, Any]]] = []
        for item in by_concept.values():
            best = max(
                _candidate_score(phrase, known_term)
                for known_term in item["known"]
                if known_term
            )
            scored.append((best, item))

        scored.sort(key=lambda x: -x[0])
        best_score, best_item = scored[0]
        second_score = scored[1][0] if len(scored) > 1 else 0.0

        if best_score < 0.88 or (best_score - second_score) < 0.10:
            continue

        row = db.execute(
            text(
                """
                INSERT INTO semantic_term_learning(
                    profile_id, concept_id, term, normalized_term,
                    status, confidence, usage_count, source
                )
                VALUES(
                    :profile_id, :concept_id, :term, :normalized,
                    'suggested', :confidence, 1, 'question'
                )
                ON CONFLICT (profile_id, concept_id, normalized_term)
                DO UPDATE SET
                    usage_count=CASE
                        WHEN semantic_term_learning.last_seen_at
                             < now() - interval '10 minutes'
                        THEN semantic_term_learning.usage_count + 1
                        ELSE semantic_term_learning.usage_count
                    END,
                    last_seen_at=now(),
                    confidence=GREATEST(
                        semantic_term_learning.confidence,
                        EXCLUDED.confidence
                    ),
                    status=CASE
                        WHEN semantic_term_learning.status='suggested'
                         AND (
                            CASE
                                WHEN semantic_term_learning.last_seen_at
                                     < now() - interval '10 minutes'
                                THEN semantic_term_learning.usage_count + 1
                                ELSE semantic_term_learning.usage_count
                            END
                         ) >= 3
                         AND GREATEST(
                            semantic_term_learning.confidence,
                            EXCLUDED.confidence
                         ) >= 0.94
                        THEN 'learned'
                        ELSE semantic_term_learning.status
                    END,
                    updated_at=now()
                RETURNING id, status, confidence, usage_count
                """
            ),
            {
                "profile_id": profile.id,
                "concept_id": best_item["concept_id"],
                "term": phrase,
                "normalized": phrase,
                "confidence": round(best_score, 4),
            },
        ).mappings().first()

        found.append({
            "id": str(row["id"]),
            "term": phrase,
            "possible_meaning": best_item["display_name"],
            "concept_id": best_item["concept_id"],
            "status": str(row["status"]),
            "confidence": float(row["confidence"]),
            "usage_count": int(row["usage_count"]),
        })

    if found:
        db.commit()

    return found
