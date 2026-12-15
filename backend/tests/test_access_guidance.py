"""Increment 06: guidance must track member metadata grants without row leaks."""
from contextlib import nullcontext
import os

os.environ.setdefault("PLATFORM_DATABASE_URL", "postgresql://test:test@127.0.0.1:1/test")

import pytest

from app.services import access_guidance, data_access


class Result:
    def __init__(self, rows):
        self.rows = rows

    def mappings(self):
        return self

    def all(self):
        return self.rows

    def first(self):
        return self.rows[0] if self.rows else None


class Registry:
    def begin_nested(self):
        return nullcontext()

    def execute(self, sql, params=None):
        sql = str(sql)
        if "FROM data_source_connections" in sql:
            return Result([{"id": "connection", "config": {"allow_personal_databricks": False}}])
        if "FROM metadata_sources" in sql:
            assert params["source_key"] == "shared"
            assert "status='ready'" in sql
            return Result([{"id": "source"}])
        if "FROM metadata_tables" in sql:
            return Result([
                {"id": "claims", "source_id": "source", "pseudo_name": "tbl_aaa", "semantic_name": "Claims", "description": ""},
                {"id": "payroll", "source_id": "source", "pseudo_name": "tbl_bbb", "semantic_name": "Payroll", "description": ""},
            ])
        if "FROM metadata_columns" in sql:
            return Result([
                {"id": "region", "source_id": "source", "table_id": "claims", "pseudo_name": "fld_aaa", "semantic_name": "Region", "description": "", "data_type": "STRING", "semantic_type": "dimension", "synonyms": [], "is_aggregatable": False},
                {"id": "secret", "source_id": "source", "table_id": "claims", "pseudo_name": "fld_bbb", "semantic_name": "Private State", "description": "", "data_type": "STRING", "semantic_type": "dimension", "synonyms": [], "is_aggregatable": False},
                {"id": "salary", "source_id": "source", "table_id": "payroll", "pseudo_name": "fld_ccc", "semantic_name": "Salary", "description": "", "data_type": "INT", "semantic_type": "metric", "synonyms": [], "is_aggregatable": True},
            ])
        raise AssertionError(f"Unexpected query: {sql}")


def test_two_members_get_different_guidance_and_revocation_is_immediate(monkeypatch):
    grants = {"alice": {"claims", "region"}, "bob": {"payroll", "salary"}}
    monkeypatch.setattr(data_access, "is_resource_allowed", lambda db, uid, kind, rid, **kw: rid in grants[uid])
    db = Registry()
    alice = access_guidance.member_guidance(db, "alice")
    bob = access_guidance.member_guidance(db, "bob")
    assert alice["fields"][0]["options"] == ["Claims"]
    assert bob["fields"][0]["options"] == ["Payroll"]
    assert "Private State" not in str(alice)
    assert "Payroll" not in str(alice)
    assert "by Region" in str(alice)
    # No domain-wide row values or guessed metrics are returned.
    assert "West" not in str(alice)
    assert "loss ratio" not in str(alice).lower()
    grants["alice"] = set()
    revoked = access_guidance.member_guidance(db, "alice")
    assert revoked["fields"] == []
    assert revoked["suggested_questions"] == []
    assert revoked["template"] is None


def test_registry_failure_returns_no_fallback_or_private_error(monkeypatch):
    def fail(*args):
        raise RuntimeError("private-database-name and secret")
    monkeypatch.setattr(access_guidance, "build_semantic_context", fail)
    result = access_guidance.member_guidance(Registry(), "alice")
    assert result["guidance_status"] == "access_unverified"
    assert not result["fields"] and not result["suggested_questions"]
    assert "secret" not in str(result)


def test_duplicate_dataset_labels_and_cross_table_groupings_are_withheld():
    result = access_guidance.guidance_from_context("""
- DATASET tbl_aaa — Claims
  - FIELD fld_aaa — Region (dimension)
- DATASET tbl_bbb — Claims
  - FIELD fld_bbb — State (dimension)
- DATASET tbl_ccc — Payroll
  - FIELD fld_ccc — Salary (metric)
""")
    assert result["fields"][0]["options"] == ["Payroll"]
    assert all("Region" not in q and "State" not in q for q in result["suggested_questions"])


@pytest.mark.parametrize("succeeded,rows,failure,available,expected", [
    (True, [[1]], None, True, "query_completed"),
    (True, [], None, True, "no_results"),
    (False, None, "access_denied", True, "access_denied"),
    (False, None, "query_failed", True, "query_failed"),
    (False, None, "connection_unavailable", True, "connection_unavailable"),
    (False, None, None, True, "general_explanation"),
    (False, None, None, False, "access_denied"),
])
def test_execution_status_requires_actual_query_evidence(succeeded, rows, failure, available, expected):
    assert access_guidance.execution_outcome(succeeded=succeeded, rows=rows, failure=failure,
                                            tool_available=available) == expected


def test_guidance_api_requires_query_permission_not_genie_and_never_caches(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.routers.databricks import router
    from app.auth.dependencies import get_current_user
    from app.database import get_db
    from app.services.tenant_resolver import TenantContext

    ctx = TenantContext("alice", "Alice", "alice@example.invalid", "tenant-a", "public",
                        "Tenant A", "insurance", ["Analyst"], ["data:query"])
    monkeypatch.setattr(data_access, "is_resource_allowed", lambda db, uid, kind, rid, **kw: rid in {"claims", "region"})
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_user] = lambda: ctx
    app.dependency_overrides[get_db] = lambda: Registry()
    client = TestClient(app)
    response = client.get("/data/genie-config")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["fields"][0]["options"] == ["Claims"]
    ctx.permissions = []
    assert client.get("/data/genie-config").status_code == 403


def test_prompt_assistance_never_expands_unapproved_user_subject(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.routers.chat import router
    from app.auth.dependencies import get_current_user
    from app.database import get_db
    from app.services.tenant_resolver import TenantContext

    ctx = TenantContext("alice", "Alice", "alice@example.invalid", "tenant-a", "public",
                        "Tenant A", "insurance", ["Analyst"], ["data:query"])
    monkeypatch.setattr(data_access, "is_resource_allowed", lambda db, uid, kind, rid, **kw: rid in {"claims", "region"})
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_user] = lambda: ctx
    app.dependency_overrides[get_db] = lambda: Registry()
    client = TestClient(app)
    response = client.post("/chat/prompt-assist", json={"message": "Predict Payroll next year against national benchmarks"})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    questions = str(response.json()["suggestions"])
    assert "Payroll" not in questions and "benchmarks" not in questions
    assert "Claims" in questions
    monkeypatch.setattr(access_guidance, "build_semantic_context", lambda *args: "")
    response = client.post("/chat/prompt-assist", json={"message": "insurance"})
    assert response.json()["suggestions"] == []
    assert response.json()["improved_prompt"] == ""


@pytest.mark.parametrize("scenario,expected,used", [
    ("rows", "query_completed", True),
    ("privacy", "query_completed", True),
    ("guided", "query_completed", True),
    ("empty", "no_results", True),
    ("no_tool", "general_explanation", False),
    ("denied", "access_denied", False),
    ("connection", "connection_unavailable", False),
    ("invalid", "query_failed", False),
    ("provider_error", "query_failed", False),
])
def test_chat_records_actual_tool_outcome_and_withholds_failed_narrative(monkeypatch, scenario, expected, used):
    from types import SimpleNamespace as NS
    from fastapi.security import HTTPAuthorizationCredentials
    from app.routers import chat
    from app.services.tenant_resolver import TenantContext

    ctx = TenantContext("alice", "Alice", "alice@example.invalid", "tenant-a", "public",
                        "Tenant A", "insurance", ["Analyst"], ["data:query"])
    monkeypatch.setattr(chat.guardrails, "evaluate_input", lambda q: NS(blocked=False, events=[], processed_input=q))
    monkeypatch.setattr(chat.guardrails, "evaluate_output", lambda *a: NS(grounding_score=100, action="ALLOW"))
    monkeypatch.setattr(chat, "classify_question", lambda *a, **k: NS(ran=True, jailbreak=False, fairness_violation=False, off_topic=False))
    monkeypatch.setattr(chat, "resolve_question_terms", lambda *a, **k: {"status": "unconfigured"})
    monkeypatch.setattr(chat, "validate_resolved_question_compatibility", lambda *a: {"status": "allowed"})
    monkeypatch.setattr(chat, "log_event", lambda *a, **k: None)
    for name in ["append_message", "maybe_set_title"]:
        monkeypatch.setattr(chat.convo, name, lambda *a, **k: None)
    monkeypatch.setattr(chat.convo, "create_conversation", lambda *a: "test-conversation")
    monkeypatch.setattr(chat.convo, "get_messages", lambda *a: [{"role": "user", "content": "Count records"}])
    monkeypatch.setattr(chat, "has_any_query_access", lambda *a: True)
    monkeypatch.setattr(chat, "build_semantic_context", lambda *a: "approved model")
    monkeypatch.setattr(chat, "build_business_semantic_context", lambda *a, **k: "")
    monkeypatch.setattr(chat, "get_llm_override_for_user", lambda *a: None)

    def compile_plan(*args):
        if scenario == "guided":
            assert args[1] == {"table": "tbl_selected"}
        if scenario == "denied":
            try:
                raise data_access.DataAccessDenied("Denied")
            except data_access.DataAccessDenied as exc:
                raise chat.SemanticQueryError("Denied") from exc
        if scenario == "invalid":
            raise chat.SemanticQueryError("Invalid plan")
        return NS(physical_sql="SELECT 1", public_plan="{}", output_labels={})

    def query(*args):
        if scenario == "privacy":
            return {"columns": ["Sensitive field"], "rows": [["DO_NOT_SEND_924837"]]}
        if scenario == "provider_error":
            raise chat.DatabricksError("Private source error")
        if scenario == "connection":
            raise chat.DataSourceNotConfigured("Private error")
        return {"columns": ["Count"], "rows": [] if scenario == "empty" else [[1]]}

    monkeypatch.setattr(chat, "compile_semantic_plan", compile_plan)
    monkeypatch.setattr(chat, "get_databricks_client_for_user", lambda *a: NS(execute_sql=query))

    def provider(messages, tools, executor, **kwargs):
        assert scenario != "guided", "Guided selections must not be reinterpreted by a provider"
        if scenario != "no_tool":
            tool_reply = executor("query_semantic_data", {"plan": {}})
            if scenario == "privacy":
                assert "DO_NOT_SEND_924837" not in tool_reply
                assert "Sensitive field" not in tool_reply
                assert "DO_NOT_SEND_924837" not in str(messages)
        return NS(provider_used="offline", tool_used=False, tool_question=None,
                  text="Unverified provider narrative")

    monkeypatch.setattr(chat, "run_chat_turn", provider)
    from app.services import question_builder
    monkeypatch.setattr(question_builder, "prepare_question", lambda *a: {"question": "Count records", "plan": {"table": "tbl_selected"}})
    request = chat.ChatRequest(message="Count records", guided_selection={"dataset": "tbl_selected"} if scenario == "guided" else None)
    result = chat.send_message(request, ctx, object(),
                               HTTPAuthorizationCredentials(scheme="Bearer", credentials="test"))
    if scenario == "privacy":
        assert result.chart_data["rows"] == [["DO_NOT_SEND_924837"]]
        assert "Unverified provider narrative" not in result.reply
    assert result.execution_status == expected
    assert result.tool_used is used
    assert bool(result.processing_status) is used
    if scenario in {"empty", "denied", "connection", "invalid", "provider_error"}:
        assert "Unverified provider narrative" not in result.reply


def test_record_count_compiler_counts_null_rows_and_keeps_row_scope(monkeypatch):
    from app.services import semantic_query, connection_policy
    cid = "11111111-1111-1111-1111-111111111111"

    class DB:
        def execute(self, sql, params=None):
            if "FROM metadata_sources" in str(sql):
                return Result([{"id": "source", "catalog_name": "private", "schema_name": "gold"}])
            if "FROM metadata_tables" in str(sql):
                return Result([{"id": "claims", "physical_name": "claims", "pseudo_name": "tbl_aaa", "semantic_name": "Claims"}])
            if "FROM metadata_columns" in str(sql):
                return Result([{"id": cid, "physical_name": "region", "pseudo_name": "fld_aaa", "semantic_name": "Region", "semantic_type": "dimension", "is_aggregatable": False}])
            raise AssertionError(str(sql))

    monkeypatch.setattr(connection_policy, "metadata_source_key", lambda *a: "shared")
    monkeypatch.setattr(semantic_query, "assert_resource_allowed", lambda *a, **k: None)
    monkeypatch.setattr(semantic_query, "assert_resources_allowed", lambda *a, **k: None)
    monkeypatch.setattr(semantic_query, "get_effective_row_filter", lambda *a: {"column_id": cid, "operator": "eq", "value": "West"})
    plan = {"table": "tbl_aaa", "fields": [{"field": "fld_aaa", "aggregation": "count_rows"}]}
    compiled = semantic_query.compile_semantic_plan(DB(), plan, "alice")
    assert "COUNT(*)" in compiled.physical_sql
    assert "WHERE `region` = 'West'" in compiled.physical_sql
    assert "private" not in compiled.public_plan and "West" not in compiled.public_plan
