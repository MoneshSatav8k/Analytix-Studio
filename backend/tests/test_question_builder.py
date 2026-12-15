"""Increment 07: dependent selection, permission checks and exact query binding."""
import os
from types import SimpleNamespace

os.environ.setdefault("PLATFORM_DATABASE_URL", "postgresql://test:test@127.0.0.1:1/test")

import pytest
from app.services import question_builder as builder
from app.services import metadata_onboarding as metadata
from app.services.data_access import DataAccessDenied


def registry():
    tables = [{"id": "claims", "pseudo_name": "tbl_claims", "semantic_name": "Claims", "source_id": "s1"},
              {"id": "branches", "pseudo_name": "tbl_branches", "semantic_name": "Branches", "source_id": "s2"}]
    def field(fid, name, kind, dtype, aggregatable=False, table="claims"):
        return {"id": fid, "pseudo_name": f"fld_{fid}", "semantic_name": name, "semantic_type": kind,
                "data_type": dtype, "is_aggregatable": aggregatable, "table_id": table}
    fields = [field("amount", "Incurred Amount", "metric", "DECIMAL", True),
              field("ratio", "Loss Ratio", "metric", "DOUBLE", True),
              field("region", "Region", "dimension", "STRING"),
              field("date", "Reported Date", "date", "TIMESTAMP"),
              field("email", "Customer Email", "dimension", "STRING"),
              field("identifier", "Claim ID", "identifier", "BIGINT"),
              field("branch", "Branch Name", "dimension", "STRING", table="branches")]
    return tables, fields


@pytest.fixture
def setup(monkeypatch):
    compiled = []
    monkeypatch.setattr(builder, "authorized_metadata", lambda *a: registry())
    monkeypatch.setattr(builder, "assert_resource_allowed", lambda *a, **k: None)
    def compile_plan(db, plan, uid):
        compiled.append(plan)
        return SimpleNamespace(physical_sql="SELECT governed_result")
    monkeypatch.setattr(builder, "compile_semantic_plan", compile_plan)
    return compiled


def selection(**extra):
    return {"dataset": "tbl_claims", "measure": "fld_amount", "calculation": "sum", **extra}


def test_controls_follow_dataset_and_field_types(setup):
    datasets = builder.builder_catalog(None, "member")["datasets"]
    claims, branches = datasets
    assert [m["id"] for m in claims["measures"]] == ["records", "fld_amount", "fld_ratio"]
    assert "sum" not in claims["measures"][2]["calculations"]
    assert claims["dimensions"] == [{"id": "fld_region", "label": "Region"}]
    assert claims["dates"] == [{"id": "fld_date", "label": "Reported Date"}]
    assert branches["measures"] == [{"id": "records", "label": "Record count", "calculations": ["count_rows"]}]
    assert all("Email" not in str(d) and "Claim ID" not in str(d) for d in datasets)


def test_prepare_binds_measure_breakdown_filter_and_inclusive_dates(setup):
    prepared = builder.prepare_question(None, "member", selection(group_by="fld_region", filter_field="fld_region",
        filter_value="West", date_field="fld_date", start_date="2026-10-01", end_date="2026-10-31"))
    assert prepared["question"] == "Show total Incurred Amount in Claims by Region where Region is West using Reported Date from 2026-10-01 through 2026-10-31."
    plan = prepared["plan"]
    assert plan["table"] == "tbl_claims"
    assert plan["fields"][0]["aggregation"] == "sum"
    assert plan["filters"][-1] == {"field": "fld_date", "operator": "<", "value": "2026-11-01"}
    assert setup[-1] == plan
    assert all("Branches" not in a["question"] for a in prepared["alternatives"])
    assert all(a["selection"]["measure"] == "fld_amount" for a in prepared["alternatives"])


@pytest.mark.parametrize("changes", [
    {"dataset": "tbl_denied"}, {"measure": "fld_identifier"}, {"measure": "fld_ratio", "calculation": "sum"},
    {"group_by": "fld_branch"}, {"group_by": "fld_email"},
    {"date_field": "fld_date", "start_date": "2026-11-01", "end_date": "2026-10-01"},
    {"date_field": "fld_date", "start_date": "not-a-date", "end_date": "2026-10-01"},
    {"filter_field": "fld_region", "filter_value": "private@example.com"},
])
def test_incompatible_or_forged_selections_fail_before_compilation(setup, changes):
    with pytest.raises(builder.BuilderError):
        builder.prepare_question(None, "member", selection(**changes))
    assert setup == []


def test_revoked_dataset_cannot_use_old_builder_selection(setup, monkeypatch):
    monkeypatch.setattr(builder, "authorized_metadata", lambda *a: ([], []))
    with pytest.raises(builder.BuilderError):
        builder.prepare_question(None, "member", selection())
    assert setup == []


def test_aggregate_only_member_can_build_but_cannot_fetch_filter_values(setup, monkeypatch):
    builder.prepare_question(None, "member", selection())
    def denied(*args, **kwargs):
        raise DataAccessDenied("No detail permission")
    monkeypatch.setattr(builder, "assert_resource_allowed", denied)
    client = SimpleNamespace(execute_sql=lambda sql: pytest.fail("Denied values must not be queried"))
    with pytest.raises(DataAccessDenied):
        builder.permitted_filter_values(None, "member", "tbl_claims", "fld_region", client)


def test_filter_values_use_governed_compiler_and_withhold_counts_null_and_pii(setup):
    client = SimpleNamespace(execute_sql=lambda sql: {"rows": [["West", 5], ["East", 3], [None, 1], ["private@example.com", 2]]})
    result = builder.permitted_filter_values(None, "member", "tbl_claims", "fld_region", client)
    assert result == {"values": ["West", "East"], "truncated": False}
    assert setup[-1]["table"] == "tbl_claims"
    assert setup[-1]["fields"][0]["field"] == "fld_region"
    assert setup[-1]["order_by"][0]["alias"] == "filter_value"


def test_accessible_older_schema_is_not_lost_to_latest_schema(monkeypatch):
    class Result:
        def __init__(self, rows): self.rows = rows
        def mappings(self): return self
        def all(self): return self.rows
    class DB:
        def execute(self, sql, params):
            if "FROM metadata_sources" in str(sql):
                assert "LIMIT 1" not in str(sql)
                return Result([{"id": "latest"}, {"id": "older"}])
            if "FROM metadata_tables" in str(sql):
                return Result([{"id": params["sid"]}])
            return Result([{"table_id": params["sid"]}])
    monkeypatch.setattr(metadata, "_source_key", lambda *a: "shared")
    monkeypatch.setattr(metadata, "filter_metadata_for_user", lambda db, uid, sid, tables, columns: (tables, columns) if sid == "older" else ([], []))
    tables, columns = metadata.authorized_metadata(DB(), "member")
    assert tables == [{"id": "older"}]
    assert columns == [{"table_id": "older"}]


def test_compiler_selects_the_schema_containing_the_selected_dataset(monkeypatch):
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session
    from app.services import semantic_query, connection_policy
    engine = create_engine("sqlite://")
    with Session(engine) as db:
        db.execute(text("CREATE TABLE metadata_sources (id TEXT, source_key TEXT, status TEXT, updated_at TEXT, catalog_name TEXT, schema_name TEXT)"))
        db.execute(text("CREATE TABLE metadata_tables (id TEXT, source_id TEXT, physical_name TEXT, pseudo_name TEXT, semantic_name TEXT)"))
        db.execute(text("CREATE TABLE metadata_columns (id TEXT, source_id TEXT, table_id TEXT, physical_name TEXT, pseudo_name TEXT, semantic_name TEXT, semantic_type TEXT, is_aggregatable BOOLEAN)"))
        db.execute(text("INSERT INTO metadata_sources VALUES ('old','shared','ready','2026-01-01','catalog','claims'),('new','shared','ready','2026-10-01','catalog','branches'),('other','user:bob','ready','2026-10-02','private','personal')"))
        db.execute(text("INSERT INTO metadata_tables VALUES ('t','old','fact_claims','tbl_claims','Claims'),('t2','other','private_table','tbl_private','Private')"))
        db.execute(text("INSERT INTO metadata_columns VALUES ('c','old','t','amount','fld_amount','Amount','metric',true)"))
        monkeypatch.setattr(connection_policy, "metadata_source_key", lambda *a: "shared")
        monkeypatch.setattr(semantic_query, "assert_resource_allowed", lambda *a, **k: None)
        monkeypatch.setattr(semantic_query, "assert_resources_allowed", lambda *a, **k: None)
        monkeypatch.setattr(semantic_query, "get_effective_row_filter", lambda *a: None)
        plan = {"table": "tbl_claims", "fields": [{"field": "fld_amount", "aggregation": "sum"}]}
        compiled = semantic_query.compile_semantic_plan(db, plan, "alice")
        assert "`catalog`.`claims`.`fact_claims`" in compiled.physical_sql
        with pytest.raises(semantic_query.SemanticQueryError):
            semantic_query.compile_semantic_plan(db, {**plan, "table": "tbl_private"}, "alice")


def test_builder_endpoints_enforce_feature_permission_and_return_no_store(setup, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.routers import databricks
    from app.auth.dependencies import get_current_user
    from app.database import get_db
    from app.services.tenant_resolver import TenantContext
    ctx = TenantContext("alice", "Alice", "alice@example.invalid", "a", "public", "A", "insurance", ["Analyst"], ["data:query"])
    app = FastAPI()
    app.include_router(databricks.router)
    app.dependency_overrides[get_current_user] = lambda: ctx
    app.dependency_overrides[get_db] = lambda: None
    app.dependency_overrides[databricks.get_client] = lambda: SimpleNamespace(execute_sql=lambda sql: {"rows": [["West", 5]]})
    monkeypatch.setattr(databricks, "log_event", lambda *a, **k: None)
    client = TestClient(app)
    response = client.post("/data/question-builder/prepare", json={"selection": selection()})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["plan"]["fields"][0]["aggregation"] == "sum"
    values = client.post("/data/question-builder/filter-values", json={"dataset": "tbl_claims", "field": "fld_region"})
    assert values.status_code == 200 and values.json()["values"] == ["West"]
    assert values.headers["cache-control"] == "no-store"
    ctx.permissions = []
    assert client.post("/data/question-builder/prepare", json={"selection": selection()}).status_code == 403
