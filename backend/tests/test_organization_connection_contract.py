"""Regression guards for enterprise organization connection security."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def test_secret_resolver_handles_encrypted_and_legacy_refs(monkeypatch):
    from unittest.mock import Mock
    from app.services import secret_store
    from app.services.organization_auth import secret_value
    store = Mock()
    store.retrieve.return_value = 'vault-test-value'
    monkeypatch.setattr(secret_store, 'get_secret_store', Mock(return_value=store))
    for ref in ('local:test', 'azure-kv:test'):
        assert secret_value(None, ref) == 'vault-test-value'
        store.retrieve.assert_called_with(ref)
    monkeypatch.setenv('TEST_LEGACY_SOURCE_CREDENTIAL', 'env-test-value')
    assert secret_value(None, 'TEST_LEGACY_SOURCE_CREDENTIAL') == 'env-test-value'


def test_organization_status_is_non_secret():
    source = (ROOT/'app/routers/metadata.py').read_text()
    section = source.split("@router.get('/organization-connection')")[1].split("@router.put('/organization-connection')")[0]
    assert "'credential_configured'" in section
    assert "'host':" not in section and "'secret_ref':" not in section and "'pat':" not in section

def test_catalog_discovery_is_permission_protected():
    source = (ROOT/'app/routers/metadata.py').read_text()
    assert "@router.get('/managed-catalogs')" in source
    assert "require_permission('semantic:manage')" in source
