"""Tenant-local Databricks metadata onboarding and semantic registry.

The physical Databricks schema is read by the backend only. The LLM receives
pseudo identifiers plus backend-generated semantic candidates/comments; it is
never given physical table or column names. All mappings are persisted in the
current tenant database, never the platform database.
"""
import hashlib
import json
import re
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.data_source_resolver import (
    get_databricks_client_for_tenant,
    get_databricks_client_for_user,
    DataSourceNotConfigured,
    SecretNotFound,
)
from app.services.databricks_client import DatabricksError
from app.services.data_access import filter_metadata_for_user


class MetadataOnboardingError(Exception):
    pass


def _source_key(user_id: str | None, db) -> str:
    from app.services.connection_policy import metadata_source_key
    return metadata_source_key(db, user_id)


def _pseudo(prefix: str, tenant_id: str, source_key: str, catalog: str, schema: str, *parts: str) -> str:
    raw = "|".join([tenant_id, source_key, catalog, schema, *parts]).encode()
    return f"{prefix}_{hashlib.sha256(raw).hexdigest()[:16]}"


def _humanize(name: str) -> str:
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name.replace("_", " ").replace("-", " "))
    s = re.sub(r"\s+", " ", s).strip()
    replacements = {
        "id": "ID", "no": "Number", "num": "Number", "nbr": "Number",
        "amt": "Amount", "qty": "Quantity", "pct": "Percentage", "dt": "Date",
        "ts": "Timestamp", "desc": "Description", "addr": "Address",
        "dob": "Date of Birth", "prem": "Premium", "pol": "Policy",
        "cust": "Customer", "acct": "Account", "acc": "Account",
        "txn": "Transaction", "trans": "Transaction", "prod": "Product",
        "br": "Branch", "seg": "Segment", "stat": "Status",
    }
    words = []
    for w in s.split():
        lw = w.lower()
        words.append(replacements.get(lw, w.capitalize()))
    return " ".join(words) or name


def _semantic_type(data_type: str, name: str) -> tuple[str, bool]:
    t = (data_type or "").upper()
    n = name.lower()
    if any(x in n for x in ("id", "_no", "_num", "number", "code")):
        return "identifier", False
    if any(x in t for x in ("INT", "DECIMAL", "DOUBLE", "FLOAT", "NUMERIC")):
        return "metric", True
    if "DATE" in t or "TIME" in t:
        return "date", False
    if "BOOL" in t:
        return "boolean", False
    return "dimension", False


def _llm_enrich(candidates: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Disabled by design.

    Metadata onboarding is backend-only. We do not send discovered column/table
    evidence, comments, or inferred physical meanings to any external LLM.
    Future semantic curation should use deterministic rules or explicit human
    approval inside the tenant boundary.
    """
    return {}


def _client(db: Session, tenant_id: str, user_id: str | None, session_token: str | None):
    if user_id:
        return get_databricks_client_for_user(db, tenant_id, user_id, session_token)
    return get_databricks_client_for_tenant(db, tenant_id)


def get_metadata_status(db: Session, user_id: str | None = None) -> dict:
    key = _source_key(user_id, db)
    rows = db.execute(text("""
        SELECT id, source_key, platform, catalog_name, schema_name, metadata_version,
               status, enrichment_mode, last_scanned_at, last_error,
               (SELECT count(*) FROM metadata_tables mt WHERE mt.source_id = ms.id) AS table_count,
               (SELECT count(*) FROM metadata_columns mc WHERE mc.source_id = ms.id) AS column_count
        FROM metadata_sources ms
        WHERE source_key = :source_key
        ORDER BY updated_at DESC LIMIT 1
    """), {"source_key": key}).mappings().first()
    if not rows:
        return {"configured": False, "status": "not_initialized", "source_key": key, "table_count": 0, "column_count": 0}
    return dict(rows)


def provision_metadata(
    db: Session,
    tenant_id: str,
    user_id: str | None = None,
    session_token: str | None = None,
    force: bool = False,
    catalog_override: str | None = None,
    schema_override: str | None = None,
) -> dict:
    source_key = _source_key(user_id, db)
    client = _client(db, tenant_id, user_id, session_token)
    catalog = catalog_override or getattr(client, "catalog", None)
    schema = schema_override or getattr(client, "schema", None)
    if not catalog or not schema:
        raise MetadataOnboardingError("Select a discoverable catalog and schema for metadata onboarding.")
    if bool(catalog_override) != bool(schema_override):
        raise MetadataOnboardingError("Catalog and schema must be selected together.")
    if catalog_override:
        # Revalidate scope directly against source-native permissions, not cached browser discovery.
        discovered = client.list_schemas(catalog)
        values = {str(cell).casefold() for row in discovered.get("rows",[]) for cell in row if cell is not None}
        if schema.casefold() not in values:
            raise MetadataOnboardingError("Selected schema is not visible to the tenant connection.")
    existing = db.execute(text("SELECT id, metadata_version FROM metadata_sources WHERE source_key=:source_key AND catalog_name=:catalog AND schema_name=:schema"), {
        "source_key": source_key, "catalog": catalog, "schema": schema
    }).mappings().first()

    if existing and not force:
        status = db.execute(text("SELECT id, status, source_key, catalog_name, schema_name, metadata_version FROM metadata_sources WHERE id=:id"), {"id":existing["id"]}).mappings().first()
        if status and status.get("status") == "ready":
            return dict(status)

    if existing:
        source_id = str(existing["id"])
        version = int(existing["metadata_version"]) + (1 if force else 0)
        db.execute(text("""UPDATE metadata_sources SET status='discovering', metadata_version=:version,
                         last_error=NULL, updated_at=now() WHERE id=:id"""), {"id": source_id, "version": version})
        db.execute(text("DELETE FROM metadata_relationships WHERE source_id=:id"), {"id": source_id})
        db.execute(text("DELETE FROM metadata_columns WHERE source_id=:id"), {"id": source_id})
        db.execute(text("DELETE FROM metadata_tables WHERE source_id=:id"), {"id": source_id})
    else:
        row = db.execute(text("""INSERT INTO metadata_sources
             (source_key, platform, catalog_name, schema_name, status)
             VALUES (:source_key,'databricks',:catalog,:schema,'discovering') RETURNING id"""), {
             "source_key": source_key, "catalog": catalog, "schema": schema
        }).mappings().first()
        source_id = str(row["id"])

    db.commit()
    try:
        cols = client.describe_columns(catalog, schema)
        idx = {n: i for i, n in enumerate(cols["columns"])}
        tables = client.describe_tables(catalog, schema)
        tidx = {n: i for i, n in enumerate(tables["columns"])}
        table_comments = {r[tidx["table_name"]]: (r[tidx["comment"]] or "") for r in tables["rows"] if "comment" in tidx}

        table_rows: dict[str, dict] = {}
        for row in cols["rows"]:
            table = row[idx["table_name"]]
            column = row[idx["column_name"]]
            dtype = row[idx["data_type"]]
            comment = (row[idx["comment"]] if "comment" in idx else None) or ""
            table_rows.setdefault(table, {"columns": [], "comment": table_comments.get(table, "")})["columns"].append((column, dtype, comment))

        if not table_rows:
            raise MetadataOnboardingError(f"No tables found in {catalog}.{schema}.")

        table_ids: dict[str, str] = {}
        candidates = []
        for table, info in table_rows.items():
            tp = _pseudo("tbl", tenant_id, source_key, catalog, schema, table)
            tname = _humanize(table)
            r = db.execute(text("""INSERT INTO metadata_tables
                (source_id, physical_name, pseudo_name, semantic_name, description, confidence, approved)
                VALUES (:source_id,:physical,:pseudo,:semantic,:description,:confidence,false) RETURNING id"""), {
                "source_id": source_id, "physical": table, "pseudo": tp, "semantic": tname,
                "description": info["comment"] or f"Business entity represented by {tname}.", "confidence": 0.60
            }).mappings().first()
            table_ids[table] = str(r["id"])
            for column, dtype, comment in info["columns"]:
                cp = _pseudo("fld", tenant_id, source_key, catalog, schema, table, column)
                st, agg = _semantic_type(dtype, column)
                candidates.append({"pseudo_table": tp, "pseudo_column": cp, "candidate_name": _humanize(column), "data_type": dtype, "semantic_type": st, "comment": comment})
                db.execute(text("""INSERT INTO metadata_columns
                    (source_id, table_id, physical_name, pseudo_name, semantic_name, description, data_type,
                     semantic_type, synonyms, confidence, is_aggregatable, approved)
                    VALUES (:source_id,:table_id,:physical,:pseudo,:semantic,:description,:data_type,
                            :semantic_type,'[]'::jsonb,:confidence,:aggregatable,false)"""), {
                    "source_id": source_id, "table_id": table_ids[table], "physical": column, "pseudo": cp,
                    "semantic": _humanize(column), "description": comment or f"{_humanize(column)} field.",
                    "data_type": dtype, "semantic_type": st, "confidence": 0.60, "aggregatable": agg,
                })

        enriched = _llm_enrich(candidates)
        for pseudo, item in enriched.items():
            updates = {
                "pseudo": pseudo,
                "semantic": item.get("semantic_name") or None,
                "description": item.get("description") or None,
                "semantic_type": item.get("semantic_type") or None,
                "synonyms": json.dumps(item.get("synonyms") or []),
                "confidence": float(item.get("confidence", 0.75)),
            }
            db.execute(text("""UPDATE metadata_columns SET
                semantic_name=COALESCE(:semantic,semantic_name),
                description=COALESCE(:description,description),
                semantic_type=COALESCE(:semantic_type,semantic_type),
                synonyms=CAST(:synonyms AS jsonb), confidence=:confidence, updated_at=now()
                WHERE pseudo_name=:pseudo"""), updates)

        # Relationships are best-effort and use physical names only inside this backend transaction.
        try:
            rels = client.describe_relationships(catalog, schema)
            ridx = {n: i for i, n in enumerate(rels["columns"])}
            for r in rels["rows"]:
                ft, fc, tt, tc = r[ridx["from_table"]], r[ridx["from_column"]], r[ridx["to_table"]], r[ridx["to_column"]]
                from_col = db.execute(text("SELECT id FROM metadata_columns WHERE source_id=:sid AND table_id=:tid AND physical_name=:name"), {"sid": source_id, "tid": table_ids.get(ft), "name": fc}).scalar()
                to_col = db.execute(text("SELECT id FROM metadata_columns WHERE source_id=:sid AND table_id=:tid AND physical_name=:name"), {"sid": source_id, "tid": table_ids.get(tt), "name": tc}).scalar()
                if from_col and to_col:
                    db.execute(text("""INSERT INTO metadata_relationships
                        (source_id,from_table_id,from_column_id,to_table_id,to_column_id,confidence)
                        VALUES (:sid,:ft,:fc,:tt,:tc,0.90) ON CONFLICT DO NOTHING"""), {
                        "sid": source_id, "ft": table_ids[ft], "fc": from_col, "tt": table_ids[tt], "tc": to_col
                    })
        except DatabricksError:
            pass

        mode = "llm" if enriched else "deterministic"
        db.execute(text("UPDATE metadata_sources SET status='ready', enrichment_mode=:mode, last_scanned_at=now(), last_error=NULL, updated_at=now() WHERE id=:id"), {"id": source_id, "mode": mode})
        db.commit()
    except Exception as exc:
        db.rollback()
        db.execute(text("UPDATE metadata_sources SET status='failed', last_error=:error, updated_at=now() WHERE id=:id"), {"id": source_id, "error": str(exc)[:1000]})
        db.commit()
        raise

    result = db.execute(text("""SELECT id, source_key, platform, catalog_name, schema_name, metadata_version,
                              status, enrichment_mode, last_scanned_at, last_error
                              FROM metadata_sources WHERE id=:id"""), {"id":source_id}).mappings().first()
    return dict(result) if result else get_metadata_status(db,user_id)


def authorized_metadata(db: Session, user_id: str | None = None) -> tuple[list[dict], list[dict]]:
    """Collect authorized metadata across every ready schema of the selected identity."""
    source_key = _source_key(user_id, db)
    sources = db.execute(text("""SELECT id FROM metadata_sources
        WHERE source_key=:source_key AND status='ready' ORDER BY updated_at DESC, id"""),
        {"source_key": source_key}).mappings().all()
    if not sources:
        raise MetadataOnboardingError("Metadata is not ready for the selected connection identity.")
    all_tables, all_columns = [], []
    for source in sources:
        tables = db.execute(text("SELECT id,source_id,pseudo_name,semantic_name,description FROM metadata_tables WHERE source_id=:sid ORDER BY semantic_name"), {"sid": source["id"]}).mappings().all()
        columns = db.execute(text("SELECT id,source_id,table_id,pseudo_name,semantic_name,description,data_type,semantic_type,synonyms,is_aggregatable FROM metadata_columns WHERE source_id=:sid ORDER BY semantic_name"), {"sid": source["id"]}).mappings().all()
        tables, columns = filter_metadata_for_user(db, user_id, str(source["id"]),
                                                  [dict(x) for x in tables], [dict(x) for x in columns])
        all_tables.extend(tables)
        all_columns.extend(columns)
    if not all_tables or not all_columns:
        raise MetadataOnboardingError("No governed datasets are authorized for this user.")
    return all_tables, all_columns


def build_semantic_context(db: Session, user_id: str | None = None) -> str:
    tables, columns = authorized_metadata(db, user_id)
    by_table: dict[str, list] = {}
    for c in columns:
        by_table.setdefault(str(c["table_id"]), []).append(c)
    lines = [
        "APPROVED SEMANTIC MODEL. Identifiers are opaque. Never invent identifiers and never write physical SQL.",
        "Use only these IDs when creating a semantic query plan.",
    ]
    for t in tables:
        lines.append(f"- DATASET {t['pseudo_name']} — {t['semantic_name']}")
        for c in by_table.get(str(t["id"]), []):
            syn = ", ".join(json.loads(c["synonyms"] or "[]")) if isinstance(c["synonyms"], str) else ", ".join(c["synonyms"] or [])
            line = f"  - FIELD {c['pseudo_name']} — {c['semantic_name']} ({c['semantic_type'] or 'field'})"
            if syn:
                line += f"; business synonyms: {syn}"
            lines.append(line)
    return "\n".join(lines)


def translate_sql_to_physical(db: Session, sql: str, user_id: str | None = None) -> str:
    source_key = _source_key(user_id, db)
    source = db.execute(text("SELECT id FROM metadata_sources WHERE source_key=:source_key AND status='ready' ORDER BY updated_at DESC LIMIT 1"), {"source_key": source_key}).scalar()
    if not source:
        raise MetadataOnboardingError("Metadata is not ready; SQL translation is unavailable.")
    pairs = db.execute(text("""
        SELECT pseudo_name, physical_name FROM metadata_tables WHERE source_id=:sid
        UNION ALL
        SELECT pseudo_name, physical_name FROM metadata_columns WHERE source_id=:sid
    """), {"sid": source}).mappings().all()
    out = sql
    for row in sorted(pairs, key=lambda r: len(r["pseudo_name"]), reverse=True):
        physical = str(row["physical_name"]).replace("`", "``")
        pattern = rf"`?{re.escape(row['pseudo_name'])}`?"
        out = re.sub(rf"(?<![A-Za-z0-9_]){pattern}(?![A-Za-z0-9_])", f"`{physical}`", out)
    return out
