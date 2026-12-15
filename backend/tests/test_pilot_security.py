"""Deadline sprint: stop unsafe downstream work and close direct SQL bypass."""
import os
from types import SimpleNamespace as NS
os.environ.setdefault("PLATFORM_DATABASE_URL", "postgresql://test:test@127.0.0.1:1/test")

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from fastapi.security import HTTPAuthorizationCredentials
from app.auth.dependencies import get_current_user
from app.database import get_db
from app.routers import chat, databricks
from app.services.tenant_resolver import TenantContext
from app.guardrails import llm_classifier


def actor(permissions):
    return TenantContext("member", "Member", "member@example.invalid", "tenant", "public",
                         "Tenant", "insurance", ["Member"], permissions)


@pytest.mark.parametrize("permissions", [
    ["data:query"], ["data:query", "tenant:admin"], ["data:query", "schema:read_all"],
    ["data:query", "tenant:admin", "schema:read_all", "platform:manage"],
])
def test_raw_sql_requires_customer_admin_and_full_schema_access(monkeypatch, permissions):
    app = FastAPI()
    app.include_router(databricks.router)
    app.dependency_overrides[get_current_user] = lambda: actor(permissions)
    app.dependency_overrides[get_db] = lambda: None
    app.dependency_overrides[databricks.get_client] = lambda: NS(execute_sql=lambda sql: pytest.fail("Member SQL must not execute"))
    result = TestClient(app).post("/data/query", json={"sql": "SELECT * FROM confidential_table"})
    assert result.status_code == 403


def test_authorized_admin_still_has_read_only_validation(monkeypatch):
    executed = []
    app = FastAPI()
    app.include_router(databricks.router)
    app.dependency_overrides[get_current_user] = lambda: actor(["data:query", "tenant:admin", "schema:read_all"])
    app.dependency_overrides[get_db] = lambda: None
    app.dependency_overrides[databricks.get_client] = lambda: NS(execute_sql=lambda sql: executed.append(sql) or {"columns": ["one"], "rows": [[1]]})
    monkeypatch.setattr(databricks, "log_event", lambda *a, **k: None)
    client = TestClient(app)
    assert client.post("/data/query", json={"sql": "DELETE FROM claims"}).status_code == 400
    assert not executed
    assert client.post("/data/query", json={"sql": "SELECT 1 AS one"}).status_code == 200


def test_chat_safety_outage_stops_before_conversation_or_query(monkeypatch):
    monkeypatch.setattr(chat.guardrails, "evaluate_input", lambda value: NS(blocked=False, events=[], processed_input=value))
    monkeypatch.setattr(chat, "classify_question", lambda *a, **k: NS(ran=False, error="private upstream error"))
    monkeypatch.setattr(chat, "log_event", lambda *a, **k: None)
    monkeypatch.setattr(chat.convo, "create_conversation", lambda *a: pytest.fail("No conversation should be created"))
    monkeypatch.setattr(chat, "run_chat_turn", lambda *a, **k: pytest.fail("No downstream answer should run"))
    with pytest.raises(HTTPException) as exc:
        chat.send_message(chat.ChatRequest(message="Show claim totals"), actor(["data:query"]), None,
                          HTTPAuthorizationCredentials(scheme="Bearer", credentials="offline"))
    assert exc.value.status_code == 503
    assert "private upstream" not in str(exc.value.detail)


def test_genie_safety_outage_stops_before_genie_request(monkeypatch):
    monkeypatch.setattr(databricks.guardrails, "evaluate_input", lambda value: NS(blocked=False, events=[], processed_input=value))
    monkeypatch.setattr(databricks, "classify_question", lambda *a, **k: NS(ran=False, error="private upstream error"))
    monkeypatch.setattr(databricks, "log_event", lambda *a, **k: None)
    client = NS(ask_genie=lambda *a: pytest.fail("Genie must not receive the request"))
    with pytest.raises(HTTPException) as exc:
        databricks.ask_genie(databricks.GenieQuestion(question="Show claim totals"), actor(["genie:access"]), client, None)
    assert exc.value.status_code == 503


@pytest.mark.parametrize("payload", [
    "{}", '{"jailbreak":false}',
    '{"jailbreak":"false","fairness_violation":false,"off_topic":false,"off_topic_confidence":"low","reason":"ok"}',
    '{"jailbreak":null,"fairness_violation":false,"off_topic":false,"off_topic_confidence":"low","reason":"ok"}',
    '{"jailbreak":false,"fairness_violation":false,"off_topic":false,"off_topic_confidence":"maybe","reason":"ok"}',
    "not JSON",
])
def test_malformed_classifier_verdict_cannot_authorize(monkeypatch, payload):
    monkeypatch.setattr(llm_classifier, "generate_with_fallback", lambda *a, **k: NS(text=payload, provider_used="test"))
    assert not llm_classifier.classify_question("Show claim totals").ran


def test_typed_classifier_verdict_is_accepted(monkeypatch):
    payload = '{"jailbreak":false,"fairness_violation":false,"off_topic":false,"off_topic_confidence":"low","reason":"Business analysis"}'
    monkeypatch.setattr(llm_classifier, "generate_with_fallback", lambda *a, **k: NS(text=payload, provider_used="test"))
    assert llm_classifier.classify_question("Show claim totals").ran
