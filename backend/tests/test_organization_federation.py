"""Offline federation trust-boundary and token exchange tests."""
import json
from urllib.parse import parse_qs
from unittest.mock import Mock

import httpx
import pytest

from app.services import organization_auth as auth
from app.services import engine_capabilities as engines
from app.routers import metadata
from test_saas_increment import harness, connection
from test_organization_oauth import token_transport


@pytest.fixture
def runtime(monkeypatch, tmp_path):
    token = tmp_path / 'identity.jwt'
    token.write_text('header.payload.signature')
    profiles = {'customer-runtime': {'tenant_id': 'tenant-1', 'host': 'test.azuredatabricks.net',
                'client_id': 'runtime-client', 'subject_token_file': str(token)},
                'other-runtime': {'tenant_id': 'tenant-2', 'host': 'other.azuredatabricks.net',
                'client_id': 'other-client', 'subject_token_file': str(token)}}
    monkeypatch.setenv('ANALYTIX_DATABRICKS_FEDERATION_PROFILES', json.dumps(profiles))
    return token, profiles


def provider():
    return auth.FederatedTokenProvider('test.azuredatabricks.net', 'customer-runtime', 'tenant-1', ['sql', 'genie'])


def test_exchange_has_no_secret_or_basic_auth(runtime, token_transport):
    requests, _ = token_transport
    assert provider()() == 'minted-test-token'
    request = requests[0]
    body = parse_qs(request.content.decode())
    assert 'authorization' not in request.headers
    assert body == {'client_id': ['runtime-client'], 'subject_token': ['header.payload.signature'],
                    'subject_token_type': ['urn:ietf:params:oauth:token-type:jwt'],
                    'grant_type': ['urn:ietf:params:oauth:grant-type:token-exchange'], 'scope': ['genie sql']}
    assert 'header.payload.signature' not in str(request.url)


@pytest.mark.parametrize('tenant,host', [('tenant-2', 'test.azuredatabricks.net'),
                                       ('tenant-1', 'other.azuredatabricks.net'), (None, 'test.azuredatabricks.net')])
def test_wrong_tenant_or_host_blocked_before_network(runtime, token_transport, tenant, host):
    with pytest.raises(auth.OrganizationAuthError):
        auth.FederatedTokenProvider(host, 'customer-runtime', tenant, ['sql'])()
    assert not token_transport[0]


def test_rotated_assertion_read_on_refresh(runtime, token_transport, monkeypatch):
    clock = [0]
    monkeypatch.setattr(auth.time, 'monotonic', lambda: clock[0])
    supply = provider()
    supply()
    runtime[0].write_text('new.rotated.signature')
    clock[0] = 3601
    supply()
    assert parse_qs(token_transport[0][1].content.decode())['subject_token'] == ['new.rotated.signature']


def test_profile_revocation_blocks_cached_token(runtime, token_transport, monkeypatch):
    supply = provider()
    supply()
    monkeypatch.setenv('ANALYTIX_DATABRICKS_FEDERATION_PROFILES', '{}')
    with pytest.raises(auth.OrganizationAuthError): supply()
    assert len(token_transport[0]) == 1


@pytest.mark.parametrize('content', ['', 'bad', 'a.b.c\nnot-jwt', 'x' * 65537])
def test_invalid_assertion_never_sent(runtime, token_transport, content):
    runtime[0].write_text(content)
    with pytest.raises(auth.OrganizationAuthError): provider()()
    assert not token_transport[0]


def test_missing_assertion_fails_closed(runtime, token_transport):
    runtime[0].unlink()
    with pytest.raises(auth.OrganizationAuthError): provider()()
    assert not token_transport[0]


def test_trust_failure_has_no_fallback_or_error_leak(runtime, token_transport):
    requests, responses = token_transport
    responses.append(httpx.Response(401, text='private issuer details'))
    with pytest.raises(auth.OrganizationAuthError) as exc: provider()()
    assert 'private' not in str(exc.value)
    assert len(requests) == 1


def test_profile_list_is_tenant_only_and_has_no_paths(harness, runtime):
    client, actor, _ = harness
    result = client.get('/metadata/organization-connection/federation-profiles')
    assert result.json() == {'profiles': [{'id': 'customer-runtime'}]}
    assert result.headers['cache-control'] == 'no-store'
    actor.permissions = ['platform:manage', 'tenant:admin']
    assert client.get('/metadata/organization-connection/federation-profiles').status_code == 403


def payload(**updates):
    return dict(host='test.azuredatabricks.net', warehouse_id='warehouse-test',
                auth_method='workload_identity', federation_profile_id='customer-runtime', **updates)


def test_save_uses_no_vault_and_clears_old_secret_after_commit(harness, runtime, token_transport, monkeypatch):
    client, _, db = harness
    store = Mock()
    store.delete.side_effect = lambda _: (_ for _ in ()).throw(AssertionError()) if not db.commits else None
    monkeypatch.setattr(metadata, 'get_secret_store', lambda _: store)
    response = client.put('/metadata/organization-connection', json=payload())
    assert response.status_code == 200, response.text
    write = [args for sql, args in db.calls if sql.startswith('UPDATE')][0]
    assert write['ref'] is None
    config = json.loads(write['config'])
    assert config['federation_profile_id'] == 'customer-runtime'
    assert 'client_id' not in config
    store.store.assert_not_called()
    store.delete.assert_called_once_with('local:test:reference')
    assert str(runtime[0]) not in response.text


@pytest.mark.parametrize('updates', [{'pat': 'secret-pat'}, {'client_secret': 'secret-secret'},
                                    {'client_id': 'attacker-client'}, {'subject_token_file': '/tmp/attacker'}])
def test_save_rejects_credentials_and_paths(harness, runtime, token_transport, updates):
    client, _, db = harness
    response = client.put('/metadata/organization-connection', json=payload(**updates))
    assert response.status_code == 422
    assert db.commits == 0
    assert not token_transport[0]
    assert 'secret-secret' not in response.text


def test_cross_tenant_profile_cannot_be_saved(harness, runtime, token_transport):
    client, _, db = harness
    data = payload()
    data['federation_profile_id'] = 'other-runtime'
    assert client.put('/metadata/organization-connection', json=data).status_code == 422
    assert db.commits == 0
    assert not token_transport[0]


def test_shared_client_requires_tenant_binding_and_genie_scope(runtime, token_transport):
    row = connection()
    row['secret_ref'] = None
    row['config'].update(auth_method='workload_identity', federation_profile_id='customer-runtime', oauth_scopes=['sql'])
    assert engines.genie_eligibility(['genie:access'], [row]) == 'scope_not_allowed'
    row['config']['oauth_scopes'].append('genie')
    assert engines.genie_eligibility(['genie:access'], [row]) is None
    with pytest.raises(auth.OrganizationAuthError): auth.organization_client(None, row)
    client = auth.organization_client(None, row, tenant_id='tenant-1')
    assert client._headers['Authorization'] == 'Bearer minted-test-token'


def test_failed_exchange_retains_existing_connection(harness, runtime, token_transport):
    client, _, db = harness
    token_transport[1].append(httpx.Response(403, text='private trust policy'))
    response = client.put('/metadata/organization-connection', json=payload())
    assert response.status_code == 422
    assert 'private' not in response.text
    assert db.commits == 0
    assert not any(sql.startswith('UPDATE') for sql, _ in db.calls)


def test_failed_database_commit_keeps_old_secret(harness, runtime, token_transport, monkeypatch):
    client, _, db = harness
    db.commit = Mock(side_effect=RuntimeError('private database details'))
    db.rollback = Mock()
    store = Mock()
    monkeypatch.setattr(metadata, 'get_secret_store', lambda _: store)
    response = client.put('/metadata/organization-connection', json=payload())
    assert response.status_code == 500
    assert 'private' not in response.text
    db.rollback.assert_called_once()
    store.delete.assert_not_called()


@pytest.mark.parametrize('value', ['{', '[]', 'null'])
def test_bad_runtime_configuration_is_sanitized(harness, monkeypatch, value):
    monkeypatch.setenv('ANALYTIX_DATABRICKS_FEDERATION_PROFILES', value)
    response = harness[0].get('/metadata/organization-connection/federation-profiles')
    assert response.status_code == 503


def test_runtime_client_change_blocks_cached_token(runtime, token_transport, monkeypatch):
    supply = provider()
    supply()
    runtime[1]['customer-runtime']['client_id'] = 'replacement-client'
    monkeypatch.setenv('ANALYTIX_DATABRICKS_FEDERATION_PROFILES', json.dumps(runtime[1]))
    with pytest.raises(auth.OrganizationAuthError): supply()
    assert len(token_transport[0]) == 1
