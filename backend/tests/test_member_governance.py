"""Increment 08: tenant/owner isolation, reviewer separation and safe identity status."""
import os
from types import SimpleNamespace
os.environ.setdefault("PLATFORM_DATABASE_URL", "postgresql://test:test@127.0.0.1:1/test")

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from app.auth.dependencies import get_current_user
from app.database import get_db
from app.routers import governance, credentials
from app.services.tenant_resolver import TenantContext
from app.services import connection_context as context_service


def actor(uid="alice", tenant="tenant_a", permissions=None):
    return TenantContext(uid, uid, f"{uid}@example.invalid", tenant, "public", tenant,
                         "insurance", ["Member"], permissions or [])


@pytest.fixture
def harness(monkeypatch):
    sessions = {}
    for tenant in ["tenant_a", "tenant_b"]:
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        session = Session(engine)
        session.connection().connection.driver_connection.create_function("now", 0, lambda: "2026-10-25T10:00:00")
        session.execute(text("CREATE TABLE users (id TEXT, display_name TEXT)"))
        session.execute(text("CREATE TABLE governance_reviews (id TEXT, user_id TEXT, question TEXT, check_type TEXT, reason TEXT, status TEXT, created_at TEXT, reviewed_at TEXT, decision_note TEXT, reviewed_by TEXT)"))
        session.execute(text("INSERT INTO users VALUES ('alice','Alice'),('bob','Bob'),('reviewer','Reviewer')"))
        session.execute(text("INSERT INTO governance_reviews VALUES ('alice-pending','alice','Contact private@example.com','sensitive_data','internal secret','pending','2026-10-25',NULL,NULL,NULL),('bob-pending','bob','Bob private question','sensitive_data','internal secret','pending','2026-10-25',NULL,NULL,NULL)"))
        if tenant == "tenant_b":
            session.execute(text("INSERT INTO governance_reviews VALUES ('foreign-review','bob','Company B secret','sensitive_data','secret','pending','2026-10-25',NULL,NULL,NULL)"))
        session.commit()
        sessions[tenant] = session
    current = [actor()]
    app = FastAPI()
    app.include_router(governance.router)
    app.include_router(credentials.router)
    app.dependency_overrides[get_current_user] = lambda: current[0]
    app.dependency_overrides[get_db] = lambda: sessions[current[0].tenant_id]
    monkeypatch.setattr(governance, "log_event", lambda *a, **k: None)
    with TestClient(app) as client:
        yield client, current, sessions
    for session in sessions.values(): session.close()


def test_member_sees_only_own_requests_even_with_forged_user_filter(harness):
    client, current, _ = harness
    response = client.get("/governance/my-reviews?user_id=bob")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert [r["id"] for r in response.json()] == ["alice-pending"]
    assert "private@example.com" not in response.text
    assert "internal secret" not in response.text
    assert "user_name" not in response.text and "reason" not in response.text
    current[0] = actor("bob")
    assert [r["id"] for r in client.get("/governance/my-reviews").json()] == ["bob-pending"]
    assert client.get("/governance/hitl?user_id=bob").status_code == 403


def test_member_cannot_decide_by_direct_api_call(harness):
    client, _, sessions = harness
    response = client.post("/governance/hitl/bob-pending/decision", json={"decision": "approved", "note": "Reviewed safely"})
    assert response.status_code == 403
    assert sessions["tenant_a"].execute(text("SELECT status FROM governance_reviews WHERE id='bob-pending'")).scalar() == "pending"


def test_auditor_can_read_but_cannot_decide(harness):
    client, current, _ = harness
    current[0] = actor("reviewer", permissions=["audit:view"])
    assert client.get("/governance/hitl").status_code == 200
    assert client.post("/governance/hitl/bob-pending/decision", json={"decision": "approved", "note": "Reviewed safely"}).status_code == 403


def test_reviewer_without_audit_permission_can_review_others_once(harness):
    client, current, _ = harness
    current[0] = actor("reviewer", permissions=["governance:manage"])
    assert client.get("/governance/hitl").status_code == 200
    response = client.post("/governance/hitl/bob-pending/decision", json={"decision": "approved", "note": "  Checked the request  "})
    assert response.status_code == 200
    assert response.json()["status"] == "approved"
    assert client.post("/governance/hitl/bob-pending/decision", json={"decision": "rejected", "note": "Second decision"}).status_code == 404
    current[0] = actor("bob")
    row = client.get("/governance/my-reviews").json()[0]
    assert row["status"] == "approved" and row["decision_note"] == "Checked the request"


@pytest.mark.parametrize("decision", ["approved", "rejected", "hold"])
def test_even_reviewer_cannot_review_own_request(harness, decision):
    client, current, sessions = harness
    current[0] = actor("alice", permissions=["governance:manage"])
    assert client.post("/governance/hitl/alice-pending/decision", json={"decision": decision, "note": "Reviewing myself"}).status_code == 404
    assert sessions["tenant_a"].execute(text("SELECT status FROM governance_reviews WHERE id='alice-pending'")).scalar() == "pending"


def test_tenant_b_review_cannot_be_read_or_changed_from_tenant_a(harness):
    client, current, sessions = harness
    current[0] = actor("reviewer", permissions=["governance:manage"])
    assert "foreign-review" not in client.get("/governance/hitl").text
    assert client.post("/governance/hitl/foreign-review/decision", json={"decision": "approved", "note": "Other company review"}).status_code == 404
    assert sessions["tenant_b"].execute(text("SELECT status FROM governance_reviews WHERE id='foreign-review'")).scalar() == "pending"


@pytest.mark.parametrize("note", [None, "short", "          ", "x" * 1001])
def test_review_note_is_required(harness, note):
    client, current, _ = harness
    current[0] = actor("reviewer", permissions=["governance:manage"])
    assert client.post("/governance/hitl/bob-pending/decision", json={"decision": "approved", "note": note}).status_code == 422


def test_platform_console_cannot_read_customer_member_surfaces(harness):
    client, current, _ = harness
    current[0] = actor("platform", permissions=["platform:manage", "governance:manage"])
    assert client.get("/governance/my-reviews").status_code == 403
    assert client.get("/governance/hitl").status_code == 403
    assert client.get("/credentials/connection-context", headers={"Authorization": "Bearer offline"}).status_code == 403


def company(allowed=False, **config):
    return {"secret_ref": "private-secret-reference", "config": {"host": "private-host", "warehouse_id": "private-warehouse", "allow_personal_databricks": allowed, **config}}


def test_company_policy_off_ignores_all_saved_and_session_personal_credentials(monkeypatch):
    monkeypatch.setattr(context_service, "policy_connections", lambda db: [company()])
    monkeypatch.setattr(context_service, "get_session_credentials", lambda token: pytest.fail("Disabled personal credentials must not be inspected"))
    result = context_service.connection_context(object(), "alice", "token")
    assert result["mode"] == "company" and result["personal_allowed"] is False
    assert result["live_verified"] is False
    assert "private-" not in str(result)


@pytest.mark.parametrize("session,saved,expected", [
    ({"databricks_host": "personal-host", "databricks_pat": "secret", "databricks_warehouse_id": "warehouse"}, True, "personal_session"),
    ({"databricks_host": "personal-host", "databricks_pat": "secret"}, True, "personal_incomplete"),
    ({}, True, "personal_saved"), ({}, False, "company"),
])
def test_connection_selection_matches_resolver_precedence(monkeypatch, session, saved, expected):
    monkeypatch.setattr(context_service, "policy_connections", lambda db: [company(True)])
    monkeypatch.setattr(context_service, "get_session_credentials", lambda token: session)
    row = {"databricks_host": "saved-host", "databricks_warehouse_id": "warehouse", "databricks_pat_secret_ref": "secret"} if saved else None
    result = SimpleNamespace(mappings=lambda: SimpleNamespace(first=lambda: row))
    db = SimpleNamespace(execute=lambda *a: result)
    context = context_service.connection_context(db, "alice", "token")
    assert context["mode"] == expected
    assert "saved-host" not in str(context) and "personal-host" not in str(context)


def test_connection_context_api_is_private_and_uncached(harness, monkeypatch):
    client, _, _ = harness
    monkeypatch.setattr(context_service, "policy_connections", lambda db: [company()])
    result = client.get("/credentials/connection-context", headers={"Authorization": "Bearer offline"})
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    assert result.json()["mode"] == "company"
    assert "private-" not in result.text and "secret_ref" not in result.text


def test_held_review_can_be_decided_by_another_reviewer_and_filtered(harness):
    client, current, _ = harness
    current[0] = actor("reviewer", permissions=["governance:manage"])
    path = "/governance/hitl/alice-pending/decision"
    assert client.post(path, json={"decision": "hold", "note": "Need more information"}).status_code == 200
    current[0] = actor("alice")
    assert client.get("/governance/my-reviews?status=hold").json()[0]["status"] == "hold"
    assert client.get("/governance/my-reviews?status=pending").json() == []
    assert client.get("/governance/my-reviews?status=unknown").status_code == 422
    current[0] = actor("bob", permissions=["governance:manage"])
    assert client.post(path, json={"decision": "rejected", "note": "The request is unsuitable"}).json()["status"] == "rejected"


@pytest.mark.parametrize("connections,mode", [
    ([], "unconfigured"), ([company(), company()], "selection_required"),
    ([{"config": {"host": "private", "warehouse_id": "warehouse"}, "secret_ref": None}], "company_incomplete"),
    ([company(auth_method="oauth_m2m", client_id="client")], "company"),
    ([company(auth_method="oauth_m2m")], "company_incomplete"),
    ([{"config": {"host": "private", "warehouse_id": "warehouse", "auth_method": "workload_identity", "federation_profile_id": "profile"}}], "company"),
])
def test_connection_status_does_not_invent_configuration_or_live_success(monkeypatch, connections, mode):
    monkeypatch.setattr(context_service, "policy_connections", lambda db: connections)
    result = context_service.connection_context(object(), "alice", "token")
    assert result["mode"] == mode and result["live_verified"] is False
