from __future__ import annotations

from types import SimpleNamespace

from app import database


class FakeResult:
    def __init__(self, row=None):
        self._row = row

    def mappings(self):
        return self

    def first(self):
        return self._row


class FakePlatformConnection:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, statement, params):
        tenant_id = params["tenant_id"]
        return FakeResult(self.rows.get(tenant_id))

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class FakePlatformEngine:
    def __init__(self, rows):
        self.rows = rows

    def connect(self):
        return FakePlatformConnection(self.rows)


def test_tenant_database_name_resolves_only_requested_active_tenant(monkeypatch):
    tenant_a = "11111111-1111-1111-1111-111111111111"
    tenant_b = "22222222-2222-2222-2222-222222222222"

    monkeypatch.setattr(
        database,
        "platform_engine",
        FakePlatformEngine(
            {
                tenant_a: {"db_name": "tenant_alpha"},
                tenant_b: {"db_name": "tenant_beta"},
            }
        ),
    )

    assert database._tenant_database_name(tenant_a) == "tenant_alpha"
    assert database._tenant_database_name(tenant_b) == "tenant_beta"
    assert database._tenant_database_name(
        "33333333-3333-3333-3333-333333333333"
    ) is None


def test_tenant_engine_is_keyed_by_database_name(monkeypatch):
    calls = []

    class FakeEngine:
        pass

    def fake_create_engine(url, pool_pre_ping=True):
        calls.append(str(url))
        return FakeEngine()

    monkeypatch.setattr(database, "create_engine", fake_create_engine)
    database.get_tenant_engine.cache_clear()

    alpha_1 = database.get_tenant_engine("tenant_alpha")
    alpha_2 = database.get_tenant_engine("tenant_alpha")
    beta = database.get_tenant_engine("tenant_beta")

    assert alpha_1 is alpha_2
    assert beta is not alpha_1
    assert len(calls) == 2

    database.get_tenant_engine.cache_clear()
