"""Genie clarification is not successful SQL execution or chartable data."""
import os
from types import SimpleNamespace as NS
os.environ.setdefault("PLATFORM_DATABASE_URL", "postgresql://test:test@127.0.0.1:1/test")

import pytest
from app.services.genie_outcomes import normalize_genie_result, has_numeric_result
from app.services.databricks_client import DatabricksClient, DatabricksError


def test_clarification_prose_disguised_as_rows_is_not_an_analysis():
    value = normalize_genie_result({"sql": None, "summary": "Which dataset would you like?",
        "columns": ["answer"], "rows": [["Which dataset would you like?"]], "row_count": 1})
    assert value["execution_status"] == "response_only"
    assert value["rows"] == [] and value["columns"] == [] and value["row_count"] == 0
    assert value["summary"] == "Which dataset would you like?"
    assert not has_numeric_result(value)


@pytest.mark.parametrize("rows,status,numeric", [
    ([["12"]], "query_completed", True), ([], "no_results", False),
    ([["West"]], "query_completed", False), ([[None]], "query_completed", False),
    ([["0"]], "query_completed", True),
])
def test_verified_query_outcomes_preserve_actual_rows(rows, status, numeric):
    value = normalize_genie_result({"query_executed": True, "sql": "SELECT result", "columns": ["Result"], "rows": rows})
    assert value["execution_status"] == status and value["rows"] == rows
    assert has_numeric_result(value) is numeric


@pytest.mark.parametrize("statement_state,http_status,has_query", [
    ("SUCCEEDED", 200, True), ("FAILED", 200, True), ("RUNNING", 200, True),
    (None, 200, True), ("SUCCEEDED", 403, True), (None, 200, False),
])
def test_native_client_requires_statement_success_evidence(monkeypatch, statement_state, http_status, has_query):
    import app.services.databricks_client as module
    monkeypatch.setattr(module.time, "sleep", lambda *a: None)
    class Transport:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def post(self, *args, **kwargs):
            return NS(status_code=200, json=lambda: {"conversation_id": "c", "message_id": "m"})
        def get(self, url, **kwargs):
            if "/messages/" in url:
                attachments = [{"text": {"content": "Which dataset?"}}]
                if has_query: attachments.append({"query": {"statement_id": "statement", "query": "SELECT 12"}})
                return NS(status_code=200, json=lambda: {"status": "COMPLETED", "attachments": attachments})
            return NS(status_code=http_status, json=lambda: {"status": {"state": statement_state},
                "manifest": {"schema": {"columns": [{"name": "Count"}]}}, "result": {"data_array": [["12"]]}})
    client = DatabricksClient(host="test.azuredatabricks.net", token="offline", warehouse_id="w", genie_space_id="s")
    monkeypatch.setattr(client, "_http_client", lambda *a: Transport())
    if has_query and (statement_state != "SUCCEEDED" or http_status != 200):
        with pytest.raises(DatabricksError): client.ask_genie("Count records")
    else:
        result = client.ask_genie("Count records")
        assert result["query_executed"] is has_query


def test_route_does_not_ground_a_clarification_or_text_only_result(monkeypatch):
    from app.routers import databricks
    from app.services.tenant_resolver import TenantContext
    ctx = TenantContext("u", "User", "u@example.invalid", "tenant", "public", "Tenant", "insurance", ["Analyst"], ["genie:access"])
    monkeypatch.setattr(databricks.guardrails, "evaluate_input", lambda q: NS(blocked=False, events=[], processed_input=q))
    monkeypatch.setattr(databricks, "classify_question", lambda *a, **k: NS(ran=True, jailbreak=False, fairness_violation=False, provider_used="test"))
    monkeypatch.setattr(databricks, "log_event", lambda *a, **k: None)
    monkeypatch.setattr(databricks.guardrails, "evaluate_output", lambda *a: pytest.fail("No numeric grounding badge for clarification"))
    client = NS(ask_genie=lambda *a: {"summary": "Which dataset?", "columns": ["answer"], "rows": [["Which dataset?"]], "sql": None})
    result = databricks.ask_genie(databricks.GenieQuestion(question="Count records"), ctx, client, None)
    assert result["guardrails"]["grounding"] is None
    assert result["execution_status"] == "response_only" and not result["rows"]
