"""Request-level regression tests; no database or source account is contacted."""
import copy
import json
import os
from unittest.mock import Mock

os.environ.setdefault('PLATFORM_DATABASE_URL', 'postgresql+psycopg2://test:test@localhost:5432/test')

import httpx
import pytest
from fastapi import FastAPI, Depends
from fastapi.testclient import TestClient

from app.auth.dependencies import get_current_user
from app.database import get_db
from app.routers import admin, credentials, databricks, metadata
from app.services import engine_capabilities as engines
from app.services.databricks_client import DatabricksClient, DatabricksError
from app.services.tenant_resolver import TenantContext


def context(permissions):
    return TenantContext('user-1', 'Test User', 'test@example.invalid', 'tenant-1',
                         'public', 'Test Workspace', 'insurance', ['Test Role'], permissions)


def connection(platform='databricks', enabled=True):
    return {'id': 'source-1', 'platform': platform, 'secret_ref': 'local:test:reference',
            'config': {'host': 'test.azuredatabricks.net', 'warehouse_id': 'warehouse-test',
                       'genie_space_id': 'space-test', 'genie_enabled': enabled,
                       'catalog': 'approved_catalog', 'schema': 'approved_schema'}}


class Session:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []
        self.commits = 0

    def execute(self, statement, parameters=None):
        self.calls.append((str(statement), parameters))
        return self

    def mappings(self):
        return self

    def first(self):
        return self.rows[0] if self.rows else None

    def all(self):
        return self.rows

    def commit(self):
        self.commits += 1


@pytest.fixture
def harness(monkeypatch):
    app = FastAPI()
    for router in (admin.router, metadata.router, databricks.router, credentials.router):
        app.include_router(router)
    session = Session([connection()])
    actor = context(['tenant:admin', 'semantic:manage', 'data:query', 'genie:access'])
    app.dependency_overrides[get_current_user] = lambda: actor
    app.dependency_overrides[get_db] = lambda: session
    monkeypatch.setattr(metadata, 'log_event', Mock())
    return TestClient(app), actor, session


@pytest.mark.parametrize('source', ['snowflake', 'csv', 'excel', 'postgres', 'local_demo'])
def test_other_sources_cannot_offer_genie(source):
    assert engines.genie_eligibility(['genie:access'], [connection(source)]) == 'unsupported_source'


@pytest.mark.parametrize('permissions, rows, reason', [
    (['platform:manage', 'genie:access'], [connection()], 'platform_context'),
    (['data:query'], [connection()], 'permission_denied'),
    (['genie:access'], [], 'no_organization_connection'),
    (['genie:access'], [connection(), connection('snowflake')], 'source_selection_required'),
    (['genie:access'], [connection(enabled=False)], 'tenant_disabled'),
])
def test_policy_denies_ineligible_contexts(permissions, rows, reason):
    assert engines.genie_eligibility(permissions, rows) == reason


def test_old_config_is_opt_in_not_implicitly_enabled():
    row = connection()
    del row['config']['genie_enabled']
    assert engines.genie_eligibility(['genie:access'], [row]) == 'tenant_disabled'


@pytest.mark.parametrize('field', ['host', 'warehouse_id', 'genie_space_id'])
def test_incomplete_genie_configuration_is_denied(field):
    row = connection()
    row['config'][field] = None
    assert engines.genie_eligibility(['genie:access'], [row]) is not None


def test_configured_eligible_source_proceeds_to_source_verification():
    assert engines.genie_eligibility(['genie:access'], [connection()]) is None


@pytest.mark.parametrize('method,path,body', [
    ('get', '/metadata/organization-connection', None),
    ('put', '/metadata/organization-connection', {'host': 'test.azuredatabricks.net', 'warehouse_id': 'warehouse-test'}),
    ('patch', '/metadata/organization-connection/genie', {'enabled': True}),
    ('post', '/metadata/organization-connection/test', None),
    ('get', '/credentials/status', None),
    ('post', '/credentials/validate', {'databricks_host': 'test.azuredatabricks.net'}),
])
def test_platform_cannot_access_customer_credentials_even_with_tenant_permission(harness, method, path, body):
    client, actor, session = harness
    actor.permissions = ['platform:manage', 'tenant:admin', 'semantic:manage']
    response = client.request(method, path, json=body)
    assert response.status_code == 403
    assert session.calls == []


def test_ordinary_member_cannot_change_organization_connection(harness):
    client, actor, session = harness
    actor.permissions = ['data:query']
    assert client.patch('/metadata/organization-connection/genie', json={'enabled': True}).status_code == 403
    assert not session.calls


@pytest.mark.parametrize('method,path', [
    ('get', '/admin/tenants/other-tenant/query-parameters'),
    ('put', '/admin/tenants/other-tenant/query-parameters'),
    ('delete', '/admin/query-parameters/connection-id'),
])
def test_retired_platform_routes_never_read_or_mutate_tenant_data(harness, method, path):
    client, actor, session = harness
    actor.permissions = ['platform:manage']
    assert client.request(method, path, json={'host': 'untrusted'}).status_code == 410
    assert session.calls == []


def test_tenant_creation_rejects_credentials_instead_of_ignoring_them(harness):
    client, actor, session = harness
    actor.permissions = ['platform:manage']
    response = client.post('/admin/companies', json={
        'name': 'New Company', 'industry': 'insurance', 'databricks_pat': 'sample-test-credential',
    })
    assert response.status_code == 422
    assert 'sample-test-credential' not in response.text
    assert session.calls == []


def test_tenant_creation_succeeds_without_source_configuration(harness, monkeypatch):
    client, actor, session = harness
    actor.permissions = ['platform:manage']
    session.rows = []
    provision = Mock(return_value='tenant_test_database')
    monkeypatch.setattr(admin, 'provision_tenant_database', provision)
    response = client.post('/admin/companies', json={'name': 'New Company', 'industry': 'insurance'})
    assert response.status_code == 200
    assert response.json()['connection_configured'] is False
    assert provision.call_count == 1
    assert not any('data_source_connections' in query for query, _ in session.calls)


def test_genie_toggle_preserves_connection_secret_and_schema_scope(harness):
    client, _, session = harness
    before = copy.deepcopy(session.rows[0])
    response = client.patch('/metadata/organization-connection/genie', json={'enabled': False})
    assert response.status_code == 200
    update = next(parameters for query, parameters in session.calls if query.startswith('UPDATE'))
    config = json.loads(update['config'])
    assert config == {**before['config'], 'genie_enabled': False}
    assert 'secret_ref' not in update
    assert session.commits == 1


def test_space_replacement_and_missing_space_validation(harness):
    client, _, session = harness
    assert client.patch('/metadata/organization-connection/genie', json={
        'enabled': True, 'space_id': '  new-space  ',
    }).status_code == 200
    update = next(p for q, p in session.calls if q.startswith('UPDATE'))
    assert json.loads(update['config'])['genie_space_id'] == 'new-space'
    session.calls.clear()
    response = client.patch('/metadata/organization-connection/genie', json={'enabled': True, 'space_id': ''})
    assert response.status_code == 422
    assert not any(q.startswith('UPDATE') for q, _ in session.calls)


def test_toggle_rejects_arbitrary_source_or_tenant_selection(harness):
    client, _, session = harness
    assert client.patch('/metadata/organization-connection/genie', json={
        'enabled': True, 'tenant_id': 'another-tenant',
    }).status_code == 422
    assert not session.calls


def test_connection_status_does_not_disclose_identifiers_or_secret_references(harness):
    client, _, _ = harness
    response = client.get('/metadata/organization-connection')
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'no-store'
    for value in ['local:test:reference', 'warehouse-test', 'space-test', 'test.azuredatabricks.net']:
        assert value not in response.text


def test_capabilities_and_execution_fail_closed_after_access_revocation(harness, monkeypatch):
    client, _, _ = harness
    source = Mock()
    source.check_genie_access.side_effect = DatabricksError('sensitive upstream payload')
    monkeypatch.setattr(engines, 'approved_genie_client', Mock(return_value=source))
    result = client.get('/data/engine-capabilities')
    assert result.json()['genie']['available'] is False
    assert 'sensitive' not in result.text
    response = client.post('/data/ask-genie', json={'question': 'Count claims'})
    assert response.status_code == 503
    source.ask_genie.assert_not_called()


def test_disabled_genie_blocks_request_before_provider_or_guardrails(harness):
    client, _, session = harness
    session.rows[0]['config']['genie_enabled'] = False
    response = client.post('/data/ask-genie', json={'question': 'Count claims'})
    assert response.status_code == 403
    assert response.json()['detail']['code'] == 'tenant_disabled'


def test_approved_client_uses_shared_identity_never_personal_override(harness, monkeypatch):
    _, actor, session = harness
    from app.services import secret_store
    store = Mock()
    store.retrieve.return_value = 'shared-test-token'
    monkeypatch.setattr(secret_store, 'get_secret_store', Mock(return_value=store))
    client = engines.approved_genie_client(session, actor)
    assert client.token == 'shared-test-token'
    assert client.genie_space_id == 'space-test'
    assert not any('user_credentials' in query for query, _ in session.calls)


@pytest.mark.parametrize('status', [401, 403, 404, 429, 500])
def test_databricks_access_probe_sanitizes_source_failures(status, monkeypatch):
    source = DatabricksClient('test.azuredatabricks.net', 'sample-test-token', 'warehouse', 'space/test')
    requests = []
    def handler(request):
        requests.append(request)
        return httpx.Response(status, json={'error': 'private metadata'})
    monkeypatch.setattr(source, '_http_client', lambda timeout: httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(DatabricksError) as exc:
        source.check_genie_access()
    assert 'private metadata' not in str(exc.value)
    assert len(requests) == 1
    assert requests[0].url.raw_path.endswith(b'/space%2Ftest')


def test_successful_space_probe_returns_no_space_metadata(monkeypatch):
    source = DatabricksClient('test.azuredatabricks.net', 'sample-test-token', 'warehouse', 'space-test')
    monkeypatch.setattr(source, '_http_client', lambda timeout: httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={'title': 'private title'}))))
    assert source.check_genie_access() is None
