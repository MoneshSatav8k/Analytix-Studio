"""Workspace validation follows the shared authentication boundary."""
import pytest
from app.services.organization_auth import workspace_host, OrganizationAuthError

@pytest.mark.parametrize('host', ['adb-test.azuredatabricks.net', 'test.databricks.net', 'test.cloud.databricks.com'])
def test_supported_workspace_domains_present(host):
    assert workspace_host('https://' + host + '/') == host

@pytest.mark.parametrize('host', ['localhost', '127.0.0.1', 'https://trusted.azuredatabricks.net@evil.invalid',
                                 'https://test.azuredatabricks.net/api', 'test?.azuredatabricks.net',
                                 'test.azuredatabricks.net.evil.invalid', 'https://test.azuredatabricks.net:443',
                                 'test..azuredatabricks.net', 'http://test.azuredatabricks.net'])
def test_invalid_workspace_cannot_receive_credentials(host):
    with pytest.raises(OrganizationAuthError):
        workspace_host(host)
