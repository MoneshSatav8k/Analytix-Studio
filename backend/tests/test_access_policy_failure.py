"""Access policy failures must never silently become permissive access."""
from contextlib import nullcontext
import os
from types import SimpleNamespace

os.environ.setdefault("PLATFORM_DATABASE_URL", "postgresql://test:test@127.0.0.1:1/test")

import pytest
from fastapi import FastAPI
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user
from app.database import get_db
from app.routers import chat, data_access_admin
from app.services import access_guidance, data_access
from app.services.tenant_resolver import TenantContext


@pytest.fixture
def policy_db():
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE data_access_settings (id INTEGER PRIMARY KEY, enforcement_mode TEXT)"))
    with Session(engine) as session:
        yield session
    engine.dispose()


@pytest.mark.parametrize("value,insert", [(None, False), (None, True), ("", True), ("unknown", True)])
def test_missing_or_invalid_setting_cannot_authorize(policy_db, value, insert):
    if insert:
        policy_db.execute(text("INSERT INTO data_access_settings VALUES (1, :value)"), {"value": value})
    assert data_access.get_enforcement_mode_status(policy_db) == "unavailable"
    with pytest.raises(data_access.AccessPolicyUnavailable) as failure:
        data_access.get_enforcement_mode(policy_db)
    assert failure.value.status_code == 503


def test_unreadable_settings_stop_and_do_not_expose_database_error():
    class BrokenDatabase:
        def execute(self, *args):
            raise RuntimeError("private database password and endpoint")

    with pytest.raises(data_access.AccessPolicyUnavailable) as failure:
        data_access.get_enforcement_mode_status(BrokenDatabase())
    assert failure.value.status_code == 503
    assert "password" not in str(failure.value.detail)
    assert "endpoint" not in str(failure.value.detail)


@pytest.mark.parametrize("mode", ["strict", "permissive"])
def test_explicit_valid_setting_remains_available(policy_db, mode):
    policy_db.execute(text("INSERT INTO data_access_settings VALUES (1, :mode)"), {"mode": mode})
    assert data_access.get_enforcement_mode(policy_db) == mode


@pytest.mark.parametrize("kind", ["admin", "user_grant", "role_grant", "anonymous"])
def test_missing_policy_stops_existing_grant_and_admin_bypass(policy_db, monkeypatch, kind):
    monkeypatch.setattr(data_access, "_has_permission", lambda *args: kind == "admin")
    monkeypatch.setattr(data_access, "_resource_lineage", lambda db, rt, rid: data_access.ResourceRef(rt, source_id=rid))
    rule = {"resource_type": "source", "source_id": "claims", "can_query": True}
    monkeypatch.setattr(data_access, "_user_rules", lambda *args: [{**rule, "effect": "allow"}] if kind == "user_grant" else [])
    monkeypatch.setattr(data_access, "_role_rules", lambda *args: [rule] if kind == "role_grant" else [])
    user = None if kind == "anonymous" else "member"
    with pytest.raises(data_access.AccessPolicyUnavailable):
        data_access.is_resource_allowed(policy_db, user, "source", "claims")
    policy_db.execute(text("INSERT INTO data_access_settings VALUES (1, 'strict')"))
    assert data_access.is_resource_allowed(policy_db, user, "source", "claims") is (kind != "anonymous")


def test_missing_policy_blocks_query_preflight_and_concepts(policy_db):
    with pytest.raises(data_access.AccessPolicyUnavailable):
        data_access.has_any_query_access(policy_db, "member")
    with pytest.raises(data_access.AccessPolicyUnavailable):
        data_access.is_concept_allowed(policy_db, "member", "concept", "metric")


def test_guidance_hides_datasets_when_policy_cannot_be_verified(policy_db, monkeypatch):
    class GuidanceDB:
        def begin_nested(self):
            return nullcontext()

    def load_context(db, user_id):
        data_access.is_resource_allowed(policy_db, user_id, "source", "claims")
        return "PRIVATE DATASET NAME"

    monkeypatch.setattr(access_guidance, "build_semantic_context", load_context)
    result = access_guidance.member_guidance(GuidanceDB(), "member")
    assert result["guidance_status"] == "access_unverified"
    assert result["fields"] == [] and result["suggested_questions"] == []
    assert "PRIVATE DATASET NAME" not in str(result)


class _Result:
    def __init__(self, value=None):
        self.value = value

    def scalar(self):
        return self.value

    def mappings(self):
        return self

    def all(self):
        return []


class _AdminDB:
    def __init__(self):
        self.mode = None
        self.fail_policy = False

    def execute(self, sql, params=None):
        sql = str(sql)
        if "SELECT enforcement_mode FROM data_access_settings" in sql:
            if self.fail_policy:
                raise RuntimeError("sensitive db details")
            return _Result(self.mode)
        if "INSERT INTO data_access_settings" in sql:
            self.mode = params["mode"]
            return _Result()
        if "SELECT 1 FROM users WHERE id=" in sql:
            return _Result(1)
        if "SELECT count(*) FROM role_data_access" in sql:
            return _Result(1)
        if "SELECT count(*) FROM users WHERE is_active=true" in sql:
            return _Result(1)
        return _Result(0)

    def commit(self):
        pass


def _actor(permissions):
    return TenantContext("admin", "Admin", "admin@example.invalid", "tenant-a", "public",
                         "Tenant A", "insurance", ["Admin"], permissions)


def test_admin_can_see_missing_policy_and_restore_strict_mode(monkeypatch):
    db = _AdminDB()
    actor = _actor(["data_access:manage"])
    app = FastAPI()
    app.include_router(data_access_admin.router)
    app.dependency_overrides[get_current_user] = lambda: actor
    app.dependency_overrides[get_db] = lambda: db
    monkeypatch.setattr(data_access_admin, "log_event", lambda *args, **kwargs: None)
    monkeypatch.setattr(data_access, "_has_permission", lambda *args: False)
    monkeypatch.setattr(data_access, "_resource_lineage", lambda db, rt, rid: data_access.ResourceRef(rt, source_id=rid))
    monkeypatch.setattr(data_access, "_user_rules", lambda *args: [])
    monkeypatch.setattr(data_access, "_role_rules", lambda *args: [{"resource_type": "source", "source_id": "claims", "can_query": True}])
    client = TestClient(app)
    assert client.get("/data-access-admin/overview").json()["enforcement_mode"] == "unavailable"
    readiness = client.get("/data-access-admin/readiness").json()
    assert readiness["current_mode"] == "unavailable" and readiness["ready_for_strict"]
    access_request = {"user_id": "member", "resource_type": "source", "resource_id": "claims"}
    assert client.post("/data-access-admin/test-access", json=access_request).status_code == 503
    actor.permissions = []
    assert client.put("/data-access-admin/enforcement", json={"enforcement_mode": "strict"}).status_code == 403
    actor.permissions = ["data_access:manage"]
    assert client.put("/data-access-admin/enforcement", json={"enforcement_mode": "strict"}).status_code == 200
    assert client.get("/data-access-admin/overview").json()["enforcement_mode"] == "strict"
    assert client.post("/data-access-admin/test-access", json=access_request).json()["allowed"] is True
    access_request["resource_id"] = "payroll"
    assert client.post("/data-access-admin/test-access", json=access_request).json()["allowed"] is False
    db.fail_policy = True
    failure = client.get("/data-access-admin/overview")
    assert failure.status_code == 503 and "sensitive" not in failure.text


def test_chat_propagates_policy_failure_while_building_business_context(monkeypatch):
    actor = _actor(["data:query"])
    monkeypatch.setattr(chat.guardrails, "evaluate_input", lambda q: SimpleNamespace(blocked=False, events=[], processed_input=q))
    monkeypatch.setattr(chat, "classify_question", lambda *a, **k: SimpleNamespace(ran=True, jailbreak=False, fairness_violation=False, off_topic=False))
    monkeypatch.setattr(chat, "resolve_question_terms", lambda *a, **k: {"status": "unconfigured"})
    monkeypatch.setattr(chat, "validate_resolved_question_compatibility", lambda *a: {"status": "allowed"})
    monkeypatch.setattr(chat.convo, "create_conversation", lambda *a: "conversation")
    monkeypatch.setattr(chat.convo, "append_message", lambda *a: None)
    monkeypatch.setattr(chat.convo, "maybe_set_title", lambda *a: None)
    monkeypatch.setattr(chat.convo, "get_messages", lambda *a: [])
    monkeypatch.setattr(chat, "has_any_query_access", lambda *a: True)
    monkeypatch.setattr(chat, "build_semantic_context", lambda *a: "approved metadata")

    def fail_policy(*args, **kwargs):
        raise data_access.AccessPolicyUnavailable()

    monkeypatch.setattr(chat, "build_business_semantic_context", fail_policy)
    monkeypatch.setattr(chat, "run_chat_turn", lambda *a, **k: pytest.fail("Answer generation must stop"))
    with pytest.raises(data_access.AccessPolicyUnavailable):
        chat.send_message(chat.ChatRequest(message="Count claims"), actor, object(),
                          HTTPAuthorizationCredentials(scheme="Bearer", credentials="offline"))


def test_chat_with_missing_policy_does_not_execute_data_query(policy_db, monkeypatch):
    actor = _actor(["data:query"])
    monkeypatch.setattr(chat.guardrails, "evaluate_input", lambda q: SimpleNamespace(blocked=False, events=[], processed_input=q))
    monkeypatch.setattr(chat, "classify_question", lambda *a, **k: SimpleNamespace(ran=True, jailbreak=False, fairness_violation=False, off_topic=False))
    monkeypatch.setattr(chat, "resolve_question_terms", lambda *a, **k: {"status": "unconfigured"})
    monkeypatch.setattr(chat, "validate_resolved_question_compatibility", lambda *a: {"status": "allowed"})
    monkeypatch.setattr(chat.convo, "create_conversation", lambda *a: "conversation")
    monkeypatch.setattr(chat.convo, "append_message", lambda *a: None)
    monkeypatch.setattr(chat.convo, "maybe_set_title", lambda *a: None)
    monkeypatch.setattr(chat.convo, "get_messages", lambda *a: [])
    monkeypatch.setattr(chat, "compile_semantic_plan", lambda *a, **k: pytest.fail("Data plan must not execute"))
    monkeypatch.setattr(chat, "get_databricks_client_for_user", lambda *a, **k: pytest.fail("Data connection must not be used"))
    monkeypatch.setattr(chat, "run_chat_turn", lambda *a, **k: pytest.fail("Answer generation must stop"))
    with pytest.raises(data_access.AccessPolicyUnavailable):
        chat.send_message(chat.ChatRequest(message="Count claims"), actor, policy_db,
                          HTTPAuthorizationCredentials(scheme="Bearer", credentials="offline"))
