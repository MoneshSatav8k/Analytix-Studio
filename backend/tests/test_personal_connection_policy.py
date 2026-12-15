"""Request and resolver tests for Tenant Admin controlled personal connections."""
from unittest.mock import Mock
import pytest

from app.routers import credentials, metadata
from app.services import connection_policy as policy
from app.services import data_source_resolver as resolver
from app.services import metadata_onboarding as onboarding
from app.services import semantic_query, schema_context
from app.database import get_db
from test_saas_increment import harness, connection


class Result:
    def __init__(self, rows): self.rows = rows
    def mappings(self): return self
    def all(self): return self.rows
    def first(self): return self.rows[0] if self.rows else None


class PolicyDB:
    def __init__(self, allowed=False):
        self.organization = [connection()]
        if allowed is not None: self.organization[0]['config']['allow_personal_databricks'] = allowed
        self.user = None
        self.calls = []
        self.commits = 0
    def execute(self, sql, params=None):
        sql = str(sql)
        self.calls.append((sql, params))
        if sql.startswith('UPDATE data_source_connections') and params and 'allowed' in params:
            import json
            self.organization[0]['config']['allow_personal_databricks'] = json.loads(params['allowed'])
        if 'FROM data_source_connections' in sql: return Result(self.organization)
        if 'FROM user_credentials' in sql: return Result([self.user] if self.user else [])
        return Result([])
    def commit(self): self.commits += 1


@pytest.mark.parametrize('value', [False, None, 'true', 1, {}, [], 'false'])
def test_policy_requires_explicit_boolean_true(value):
    assert policy.personal_databricks_allowed(PolicyDB(value)) is False


def test_policy_no_connection_and_multiple_connections_deny():
    db = PolicyDB(True)
    db.organization.append(connection())
    assert not policy.personal_databricks_allowed(db)
    db.organization = []
    assert not policy.personal_databricks_allowed(db)


def test_policy_malformed_config_denies():
    db = PolicyDB(True)
    db.organization[0]['config'] = ['untrusted']
    assert not policy.personal_databricks_allowed(db)


@pytest.mark.parametrize('cached', [True, False])
def test_disabled_policy_skips_session_persisted_credentials_and_vault(monkeypatch, cached):
    db = PolicyDB(False)
    cache = Mock(return_value={'databricks_host': 'personal.azuredatabricks.net', 'databricks_pat': 'private-pat'} if cached else None)
    monkeypatch.setattr(resolver, 'get_session_credentials', cache)
    shared = Mock(return_value=object())
    monkeypatch.setattr(resolver, 'get_databricks_client_for_tenant', shared)
    assert resolver.get_databricks_client_for_user(db, 'tenant-1', 'user-1', 'session') is shared.return_value
    cache.assert_not_called()
    assert not any('user_credentials' in sql for sql, _ in db.calls)
    shared.assert_called_once_with(db, 'tenant-1')


def test_enabled_policy_allows_session_then_disable_applies_on_next_resolution(monkeypatch):
    db = PolicyDB(True)
    monkeypatch.setattr(resolver, 'get_session_credentials', lambda _: {
        'databricks_host': 'personal.azuredatabricks.net', 'databricks_pat': 'personal-pat', 'databricks_warehouse_id': 'personal-wh'})
    shared = object()
    monkeypatch.setattr(resolver, 'get_databricks_client_for_tenant', lambda *_: shared)
    assert resolver.get_databricks_client_for_user(db, 'tenant-1', 'user-1', 'session').host == 'personal.azuredatabricks.net'
    db.organization[0]['config']['allow_personal_databricks'] = False
    assert resolver.get_databricks_client_for_user(db, 'tenant-1', 'user-1', 'session') is shared


def test_enabled_policy_allows_persisted_credentials(monkeypatch):
    from app.services import secret_store
    db = PolicyDB(True)
    db.user = {'databricks_host': 'personal.azuredatabricks.net', 'databricks_warehouse_id': 'warehouse',
               'databricks_pat_secret_ref': 'local:private', 'databricks_genie_space_id': None,
               'databricks_catalog': None, 'databricks_schema': None}
    store = Mock()
    store.retrieve.return_value = 'private-token'
    monkeypatch.setattr(secret_store, 'get_secret_store', lambda _: store)
    client = resolver.get_databricks_client_for_user(db, 'tenant-1', 'user-1')
    assert client.token == 'private-token'
    store.retrieve.assert_called_once_with('local:private')


@pytest.mark.parametrize('method,path,body', [
    ('post', '/credentials/', {'databricks_host': 'personal.azuredatabricks.net', 'persist': False}),
    ('post', '/credentials/', {'databricks_pat': 'private-pat', 'persist': True}),
    ('post', '/credentials/validate', {'databricks_pat': 'private-pat'}),
    ('post', '/credentials/validate', {'databricks_catalog': 'catalog-only'}),
    ('put', '/credentials/rotate-pat', {'secret': 'private-pat'}),
])
def test_direct_api_cannot_bypass_disabled_policy(harness, monkeypatch, method, path, body):
    client, _, db = harness
    probe = Mock(side_effect=AssertionError('must not contact source or store secret'))
    monkeypatch.setattr(credentials, '_test_databricks', probe)
    monkeypatch.setattr(credentials, 'get_secret_store', probe)
    monkeypatch.setattr(credentials, 'set_session_credentials', probe)
    response = client.request(method, path, json=body, headers={'Authorization': 'Bearer test-session'})
    assert response.status_code == 403, response.text
    assert 'private-pat' not in response.text
    probe.assert_not_called()
    assert db.commits == 0


def request_db(harness, db):
    client = harness[0]
    client.app.dependency_overrides[get_db] = lambda: db
    return client


def test_admin_toggle_can_be_saved_and_reports_current_policy(harness):
    db = PolicyDB()
    client = request_db(harness, db)
    response = client.patch('/metadata/organization-connection/personal-policy', json={'allowed': True})
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'no-store'
    assert db.commits == 1
    assert policy.personal_databricks_allowed(db)
    assert client.get('/metadata/organization-connection').json()['personal_databricks_allowed'] is True
    assert client.patch('/metadata/organization-connection/personal-policy', json={'allowed': False}).status_code == 200
    assert not policy.personal_databricks_allowed(db)


@pytest.mark.parametrize('permissions', [['data:query'], ['platform:manage', 'tenant:admin']])
def test_only_customer_tenant_admin_can_change_policy(harness, permissions):
    harness[1].permissions = permissions
    response = harness[0].patch('/metadata/organization-connection/personal-policy', json={'allowed': True})
    assert response.status_code == 403
    assert harness[2].commits == 0


@pytest.mark.parametrize('allowed', ['true', 1, None])
def test_policy_api_rejects_ambiguous_booleans(harness, allowed):
    assert harness[0].patch('/metadata/organization-connection/personal-policy', json={'allowed': allowed}).status_code == 422


def test_policy_cannot_be_enabled_without_unique_organization_source(harness):
    db = PolicyDB()
    db.organization = []
    client = request_db(harness, db)
    assert client.patch('/metadata/organization-connection/personal-policy', json={'allowed': True}).status_code == 409
    db.organization = [connection(), connection()]
    assert client.patch('/metadata/organization-connection/personal-policy', json={'allowed': True}).status_code == 409


def test_personal_status_reports_retained_credentials_inactive(harness):
    db = PolicyDB(False)
    db.user = {'databricks_host': 'personal.azuredatabricks.net', 'databricks_warehouse_id': 'wh',
               'databricks_genie_space_id': None, 'databricks_pat_secret_ref': 'local:secret',
               'llm_mode': 'platform', 'llm_provider': None, 'llm_api_key_secret_ref': None}
    client = request_db(harness, db)
    response = client.get('/credentials/status', headers={'Authorization': 'Bearer test-session'})
    assert response.status_code == 200
    assert response.json()['personal_databricks_allowed'] is False
    assert response.json()['databricks_pat_configured'] is True
    assert 'local:secret' not in response.text


def test_stored_test_does_not_retrieve_or_probe_disabled_personal_token(harness, monkeypatch):
    db = PolicyDB(False)
    db.user = {'databricks_host': 'personal.azuredatabricks.net', 'databricks_warehouse_id': 'wh',
               'databricks_pat_secret_ref': 'local:private', 'llm_provider': None, 'llm_api_key_secret_ref': None}
    client = request_db(harness, db)
    store = Mock()
    monkeypatch.setattr(credentials, 'get_secret_store', lambda _: store)
    probe = Mock()
    monkeypatch.setattr(credentials, '_test_databricks', probe)
    monkeypatch.setattr(credentials, 'log_event', Mock())
    response = client.post('/credentials/test', headers={'Authorization': 'Bearer test-session'})
    assert response.status_code == 200
    assert response.json()['databricks'] is None
    store.retrieve.assert_not_called()
    probe.assert_not_called()


def test_llm_only_validation_still_allowed(harness, monkeypatch):
    probe = Mock(return_value={'ok': True, 'detail': 'test'})
    monkeypatch.setattr(credentials, '_test_llm', probe)
    monkeypatch.setattr(credentials, 'log_event', Mock())
    response = harness[0].post('/credentials/validate', json={'llm_provider': 'openai', 'llm_api_key': 'test-only'})
    assert response.status_code == 200
    probe.assert_called_once_with('openai', 'test-only')


def test_metadata_and_compiler_use_shared_source_when_disabled():
    db = PolicyDB(False)
    assert policy.metadata_source_key(db, 'user-1') == 'shared'
    status = onboarding.get_metadata_status(db, 'user-1')
    assert status['source_key'] == 'shared'
    with pytest.raises(semantic_query.SemanticQueryError): semantic_query.compile_semantic_plan(db, {'table': 'anything'}, 'user-1')
    source_queries = [p for sql, p in db.calls if 'FROM metadata_sources' in sql]
    assert source_queries and all(p['source_key'] == 'shared' for p in source_queries)
    db.organization[0]['config']['allow_personal_databricks'] = True
    assert policy.metadata_source_key(db, 'user-1') == 'user:user-1'


def test_disabled_policy_cannot_reuse_old_personal_schema_cache(monkeypatch):
    import time
    db = PolicyDB(False)
    monkeypatch.setattr(schema_context, '_cache', {'tenant-1:user-1': (time.time(), 'old-personal-schema')})
    monkeypatch.setattr(schema_context, 'get_databricks_client_for_user', lambda *_: Mock(catalog=None, schema=None))
    with pytest.raises(schema_context.SchemaNotAvailable):
        schema_context.get_schema_context_for_tenant(db, 'tenant-1', 'user-1', 'session')


def test_disabling_personal_connections_still_allows_deleting_secrets(harness, monkeypatch):
    db = PolicyDB(False)
    db.user = {'databricks_pat_secret_ref': 'local:private', 'llm_api_key_secret_ref': None}
    client = request_db(harness, db)
    store = Mock()
    monkeypatch.setattr(credentials, 'get_secret_store', lambda _: store)
    monkeypatch.setattr(credentials, 'log_event', Mock())
    clear = Mock()
    monkeypatch.setattr(credentials, 'clear_session_credentials', clear)
    response = client.delete('/credentials/', headers={'Authorization': 'Bearer test-session'})
    assert response.status_code == 200
    store.delete.assert_called_once_with('local:private')
    clear.assert_called_once_with('test-session')
    assert db.commits == 1


def test_cached_personal_test_is_not_probed_when_disabled(harness, monkeypatch):
    client = request_db(harness, PolicyDB(False))
    monkeypatch.setattr(credentials, 'get_session_credentials', lambda _: {
        'databricks_host': 'personal.azuredatabricks.net', 'databricks_pat': 'private', 'databricks_warehouse_id': 'wh'})
    probe = Mock()
    monkeypatch.setattr(credentials, '_test_databricks', probe)
    monkeypatch.setattr(credentials, 'log_event', Mock())
    response = client.post('/credentials/test', headers={'Authorization': 'Bearer test-session'})
    assert response.status_code == 200
    assert response.json()['databricks'] is None
    probe.assert_not_called()


def test_workspace_change_preserves_tenant_personal_policy(harness, monkeypatch):
    import json
    client, _, db = harness
    db.rows[0]['config']['allow_personal_databricks'] = True
    store = Mock()
    store.store.return_value = 'local:new'
    monkeypatch.setattr(metadata, 'get_secret_store', lambda _: store)
    response = client.put('/metadata/organization-connection', json={
        'host': 'new.azuredatabricks.net', 'warehouse_id': 'new-warehouse', 'pat': 'new-secret-pat', 'auth_method': 'pat'})
    assert response.status_code == 200
    config = [json.loads(p['config']) for sql, p in db.calls if sql.startswith('UPDATE')][0]
    assert config['allow_personal_databricks'] is True
    assert config['host'] == 'new.azuredatabricks.net'
