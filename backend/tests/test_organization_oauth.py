"""OAuth wire contract, expiry, isolation and safe connection changes."""
import json
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import httpx
import pytest

from app.services import organization_auth as auth
from app.services import engine_capabilities as engines
from app.routers import metadata
from test_saas_increment import harness, connection


@pytest.fixture
def token_transport(monkeypatch):
    requests = []
    responses = []
    real_client = httpx.Client
    def handler(request):
        requests.append(request)
        return responses.pop(0) if responses else httpx.Response(200, json={
            'access_token': 'minted-test-token', 'expires_in': 3600, 'token_type': 'Bearer',
        })
    monkeypatch.setattr(auth.httpx, 'Client', lambda **kwargs: real_client(
        transport=httpx.MockTransport(handler), **kwargs))
    return requests, responses


def provider(secret='oauth-test-secret'):
    return auth.OAuthTokenProvider('test.azuredatabricks.net', 'client-test', lambda: secret, ['sql', 'genie'])


def test_oauth_wire_contract_has_no_credentials_in_url(token_transport):
    requests, _ = token_transport
    assert provider()() == 'minted-test-token'
    request = requests[0]
    assert str(request.url) == 'https://test.azuredatabricks.net/oidc/v1/token'
    assert request.method == 'POST'
    assert request.headers['Authorization'].startswith('Basic ')
    assert b'grant_type=client_credentials' in request.content
    assert b'scope=genie+sql' in request.content
    assert 'oauth-test-secret' not in str(request.url)


def test_tokens_are_reused_and_refreshed_before_expiry(token_transport, monkeypatch):
    requests, responses = token_transport
    clock = [100.0]
    monkeypatch.setattr(auth.time, 'monotonic', lambda: clock[0])
    responses.extend([httpx.Response(200, json={'access_token': 'first-token', 'expires_in': 100, 'token_type': 'Bearer'}),
                      httpx.Response(200, json={'access_token': 'renewed-token', 'expires_in': 100, 'token_type': 'Bearer'})])
    supply = provider()
    assert supply() == 'first-token'
    clock[0] = 189
    assert supply() == 'first-token'
    clock[0] = 191
    assert supply() == 'renewed-token'
    assert len(requests) == 2


def test_failed_refresh_never_returns_old_token(token_transport, monkeypatch):
    _, responses = token_transport
    clock = [100.0]
    monkeypatch.setattr(auth.time, 'monotonic', lambda: clock[0])
    responses.extend([httpx.Response(200, json={'access_token': 'old-token', 'expires_in': 10, 'token_type': 'Bearer'}),
                      httpx.Response(401, text='sensitive upstream body')])
    supply = provider()
    supply()
    clock[0] = 111
    with pytest.raises(auth.OrganizationAuthError) as exc: supply()
    assert supply._token is None
    assert 'sensitive' not in str(exc.value)


@pytest.mark.parametrize('body', [
    {}, {'access_token': '', 'expires_in': 3600, 'token_type': 'Bearer'},
    {'access_token': 'test', 'expires_in': -1, 'token_type': 'Bearer'},
    {'access_token': 'test', 'expires_in': float('inf'), 'token_type': 'Bearer'},
    {'access_token': 'test\r\nheader', 'expires_in': 3600, 'token_type': 'Bearer'},
    {'access_token': 'test', 'expires_in': 3600, 'token_type': 'Basic'},
])
def test_invalid_token_responses_fail_closed(token_transport, body):
    _, responses = token_transport
    # JSONResponse rejects non-standard infinity; emulate an upstream JSON body.
    responses.append(httpx.Response(200, content=json.dumps(body)))
    with pytest.raises(auth.OrganizationAuthError): provider()()


def test_oauth_redirect_is_not_followed(token_transport):
    requests, responses = token_transport
    responses.append(httpx.Response(302, headers={'location': 'https://untrusted.invalid/token'}))
    with pytest.raises(auth.OrganizationAuthError): provider()()
    assert len(requests) == 1


def test_concurrent_calls_mint_one_token_per_client(token_transport):
    requests, _ = token_transport
    supply = provider()
    with ThreadPoolExecutor(max_workers=4) as executor:
        assert list(executor.map(lambda _: supply(), range(8))) == ['minted-test-token'] * 8
    assert len(requests) == 1


def test_different_clients_do_not_share_cached_tokens(token_transport):
    requests, responses = token_transport
    responses.extend([httpx.Response(200, json={'access_token': 'tenant-a-token', 'expires_in': 3600, 'token_type': 'Bearer'}),
                      httpx.Response(200, json={'access_token': 'tenant-b-token', 'expires_in': 3600, 'token_type': 'Bearer'})])
    a, b = provider('tenant-a-secret'), provider('tenant-b-secret')
    assert a() == 'tenant-a-token'
    assert b() == 'tenant-b-token'
    assert a() == 'tenant-a-token'
    assert len(requests) == 2


def test_client_resolves_fresh_headers_during_polling():
    supply = Mock(side_effect=['first-token', 'second-token'])
    client = auth.DatabricksClient('test.azuredatabricks.net', None, 'warehouse', token_provider=supply)
    assert client._headers['Authorization'] == 'Bearer first-token'
    assert client._headers['Authorization'] == 'Bearer second-token'


def oauth_payload(**changes):
    return {'host': 'test.azuredatabricks.net', 'warehouse_id': 'warehouse-test',
            'auth_method': 'oauth_m2m', 'client_id': 'client-test',
            'client_secret': 'candidate-test-secret', 'oauth_scopes': ['sql', 'genie'], **changes}


def test_oauth_save_validates_then_commits_then_retires_old_secret(harness, monkeypatch):
    client, _, session = harness
    events = []
    monkeypatch.setattr(auth, 'OAuthTokenProvider', Mock(return_value=lambda: events.append('validate') or 'token'))
    store = Mock()
    store.store.side_effect = lambda *args: events.append('store') or 'local:new-reference'
    store.delete.side_effect = lambda *args: events.append('delete')
    monkeypatch.setattr(metadata, 'get_secret_store', Mock(return_value=store))
    monkeypatch.setattr(session, 'commit', lambda: events.append('commit'))
    response = client.put('/metadata/organization-connection', json=oauth_payload())
    assert response.status_code == 200
    assert events == ['validate', 'store', 'commit', 'delete']
    config = json.loads(next(p for q, p in session.calls if q.startswith('UPDATE'))['config'])
    assert config['auth_method'] == 'oauth_m2m'
    assert config['client_id'] == 'client-test'
    assert 'candidate-test-secret' not in json.dumps(config) + response.text
    assert response.json()['genie_enabled'] is False


def test_invalid_oauth_never_stores_or_changes_connection(harness, monkeypatch):
    client, _, session = harness
    monkeypatch.setattr(auth, 'OAuthTokenProvider', Mock(side_effect=auth.OrganizationAuthError('auth failed')))
    store = Mock()
    monkeypatch.setattr(metadata, 'get_secret_store', store)
    response = client.put('/metadata/organization-connection', json=oauth_payload())
    assert response.status_code == 422
    store.assert_not_called()
    assert not any(q.startswith('UPDATE') for q, _ in session.calls)


def test_failed_connection_commit_preserves_old_secret(harness, monkeypatch):
    client, _, session = harness
    monkeypatch.setattr(auth, 'OAuthTokenProvider', Mock(return_value=lambda: 'token'))
    store = Mock()
    store.store.return_value = 'local:new-reference'
    monkeypatch.setattr(metadata, 'get_secret_store', Mock(return_value=store))
    monkeypatch.setattr(session, 'commit', Mock(side_effect=RuntimeError('simulated write failure')))
    session.rollback = Mock()
    response = client.put('/metadata/organization-connection', json=oauth_payload())
    assert response.status_code == 500
    store.delete.assert_called_once_with('local:new-reference')


@pytest.mark.parametrize('changes', [
    {'auth_method': 'oauth_m2m', 'client_id': 'client-test'},
    {'host': 'other.azuredatabricks.net'},
])
def test_identity_or_workspace_change_requires_new_secret(harness, changes):
    client, _, session = harness
    response = client.put('/metadata/organization-connection', json={
        'host': 'test.azuredatabricks.net', 'warehouse_id': 'warehouse-test', **changes,
    })
    assert response.status_code == 422
    assert not any(q.startswith('UPDATE') for q, _ in session.calls)


def test_unchanged_pat_remains_usable_without_new_credential(harness):
    client, _, session = harness
    response = client.put('/metadata/organization-connection', json={
        'host': 'test.azuredatabricks.net', 'warehouse_id': 'warehouse-test', 'auth_method': 'pat',
    })
    assert response.status_code == 200
    assert next(p for q, p in session.calls if q.startswith('UPDATE'))['ref'] == 'local:test:reference'


def test_validation_does_not_echo_secret_values(harness):
    client, _, _ = harness
    response = client.put('/metadata/organization-connection', json=oauth_payload(client_secret='short'))
    assert response.status_code == 422
    assert 'short' not in response.text
    assert response.headers['cache-control'] == 'no-store'


def test_pat_and_oauth_fields_cannot_be_mixed(harness):
    client, _, session = harness
    assert client.put('/metadata/organization-connection', json=oauth_payload(pat='legacy-pat')).status_code == 422
    assert not any(q.startswith('UPDATE') for q, _ in session.calls)


def test_sql_only_oauth_cannot_enable_genie(harness):
    client, _, session = harness
    session.rows[0]['config'].update(auth_method='oauth_m2m', client_id='client-test', oauth_scopes=['sql'])
    assert client.patch('/metadata/organization-connection/genie', json={'enabled': True}).status_code == 422
    assert engines.genie_eligibility(['genie:access'], session.rows) == 'scope_not_allowed'


def test_oauth_status_does_not_return_client_id_or_secret(harness):
    client, _, session = harness
    session.rows[0]['config'].update(auth_method='oauth_m2m', client_id='private-client-id', oauth_scopes=['sql'])
    response = client.get('/metadata/organization-connection')
    assert response.json()['auth_method'] == 'oauth_m2m'
    assert 'private-client-id' not in response.text
    assert 'local:test:reference' not in response.text


def test_organization_oauth_used_for_shared_sql_and_genie(monkeypatch, harness):
    from app.services.data_source_resolver import get_databricks_client_for_tenant
    _, actor, session = harness
    session.rows[0]['config'].update(auth_method='oauth_m2m', client_id='client-test', oauth_scopes=['sql', 'genie'])
    supply = Mock(return_value='oauth-access-token')
    monkeypatch.setattr(auth, 'OAuthTokenProvider', Mock(return_value=supply))
    assert get_databricks_client_for_tenant(session, actor.tenant_id)._headers['Authorization'] == 'Bearer oauth-access-token'
    assert engines.approved_genie_client(session, actor)._headers['Authorization'] == 'Bearer oauth-access-token'
