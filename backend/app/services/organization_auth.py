"""Organization-scoped Databricks auth; no implicit PAT/OAuth fallback.

OAuth tokens are cached only in the individual client/provider instance. This
avoids a global cross-tenant credential cache. Each new API request resolves
the current stored connection again; long-running polls renew before expiry.
"""
import json
import stat
from pathlib import Path
import math
import os
import re
import threading
import time
from collections.abc import Callable

import httpx

from app.services.databricks_client import DatabricksClient, DatabricksError
from app.services import secret_store
from app.services.secret_store import SecretStoreError


class OrganizationAuthError(DatabricksError):
    pass


def workspace_host(value: str) -> str:
    host = value.strip().removeprefix('https://').rstrip('/').lower()
    labels = host.split('.')
    if (len(host) > 253 or not all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label) for label in labels)
            or not host.endswith(('.azuredatabricks.net', '.databricks.net', '.cloud.databricks.com'))):
        raise OrganizationAuthError('Enter a valid Databricks workspace hostname')
    return host


def secret_value(db, ref: str) -> str:
    try:
        value = secret_store.get_secret_store(db).retrieve(ref) if ref.startswith(('local:', 'azure-kv:')) else os.getenv(ref)
    except (SecretStoreError, TypeError, AttributeError):
        raise OrganizationAuthError('Organization credential is unavailable') from None
    if not value:
        raise OrganizationAuthError('Organization credential is unavailable')
    return value


def oauth_scopes(values) -> list[str]:
    if (not isinstance(values, list) or not values or 'sql' not in values
            or any(scope not in ('sql', 'genie') for scope in values)):
        raise OrganizationAuthError('OAuth scopes must include sql and may also include genie')
    return sorted(set(values))


class OAuthTokenProvider:
    def __init__(self, host: str, client_id: str, get_secret: Callable[[], str], scopes: list[str]):
        self.host = workspace_host(host)
        if not client_id or not re.fullmatch(r'[A-Za-z0-9-]{1,128}', client_id):
            raise OrganizationAuthError('A valid Databricks OAuth client ID is required')
        self.client_id = client_id
        self.scopes = oauth_scopes(scopes)
        self._get_secret = get_secret
        self._token = None
        self._deadline = 0.0
        self._lock = threading.Lock()

    def __call__(self) -> str:
        with self._lock:
            if self._token is not None and time.monotonic() < self._deadline:
                return self._token
            # Clear expired state before attempting refresh. Failure must not
            # return an expired token or select another identity/provider.
            self._token = None
            try:
                started = time.monotonic()
                result = self._exchange()
                token = result['access_token']
                ttl = float(result['expires_in'])
                if (not isinstance(token, str) or not token or len(token) > 65536
                        or any(c.isspace() for c in token) or result.get('token_type', '').lower() != 'bearer'
                        or not math.isfinite(ttl) or not 0 < ttl <= 86400):
                    raise ValueError('Invalid token response')
                self._deadline = started + ttl - min(60, ttl * 0.1)
                if self._deadline <= time.monotonic():
                    raise ValueError('Token already expired')
                self._token = token
                return token
            except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError, OrganizationAuthError):
                raise OrganizationAuthError('Databricks OAuth authentication failed. Check the identity, scopes, trust configuration and workspace access.') from None


    def _exchange(self):
        with httpx.Client(timeout=15, verify=DatabricksClient._ssl_context(), follow_redirects=False) as client:
            response = client.post(
                f'https://{self.host}/oidc/v1/token',
                auth=httpx.BasicAuth(self.client_id, self._get_secret()),
                data={'grant_type': 'client_credentials', 'scope': ' '.join(self.scopes)},
            )
            response.raise_for_status()
            return response.json()


def federation_profiles():
    """Deployment-owned configuration; never accept file paths from tenant input."""
    try:
        profiles = json.loads(os.getenv('ANALYTIX_DATABRICKS_FEDERATION_PROFILES', '{}'))
        if not isinstance(profiles, dict):
            raise ValueError()
        return profiles
    except (ValueError, TypeError):
        raise OrganizationAuthError('Runtime identity configuration is unavailable') from None


def federation_profile(profile_id, tenant_id, host=None):
    if not isinstance(profile_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', profile_id):
        raise OrganizationAuthError('Runtime identity profile is invalid')
    profile = federation_profiles().get(profile_id)
    if (not tenant_id or not isinstance(profile, dict)
            or str(profile.get('tenant_id')) != str(tenant_id)):
        raise OrganizationAuthError('Runtime identity is unavailable for this tenant')
    try:
        bound_host = workspace_host(profile.get('host', ''))
        client_id = profile['client_id']
        path = profile['subject_token_file']
        if (host is not None and workspace_host(host) != bound_host
                or not isinstance(client_id, str) or not re.fullmatch(r'[A-Za-z0-9-]{1,128}', client_id)
                or not isinstance(path, str) or not Path(path).is_absolute()):
            raise ValueError()
    except (ValueError, KeyError, TypeError, AttributeError):
        raise OrganizationAuthError('Runtime identity binding is invalid') from None
    return dict(profile, host=bound_host)


class FederatedTokenProvider(OAuthTokenProvider):
    def __init__(self, host, profile_id, tenant_id, scopes):
        profile = federation_profile(profile_id, tenant_id, host)
        super().__init__(host, profile['client_id'], lambda: '', scopes)
        self.profile_id, self.tenant_id = profile_id, tenant_id

    def __call__(self):
        # Revalidate deployment binding even while the access token is cached.
        profile = federation_profile(self.profile_id, self.tenant_id, self.host)
        if profile['client_id'] != self.client_id:
            raise OrganizationAuthError('Runtime identity changed; reconnect')
        return super().__call__()

    def _exchange(self):
        profile = federation_profile(self.profile_id, self.tenant_id, self.host)
        try:
            with open(profile['subject_token_file'], 'rb', opener=lambda path, flags: os.open(path, flags | os.O_NONBLOCK)) as source:
                file_stat = os.fstat(source.fileno())
                if not stat.S_ISREG(file_stat.st_mode) or file_stat.st_size > 65536:
                    raise ValueError()
                assertion = source.read(65537).decode('ascii').strip()
            if len(assertion) > 65536 or not re.fullmatch(r'[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+', assertion):
                raise ValueError()
        except (OSError, ValueError, UnicodeError):
            raise OrganizationAuthError('Runtime identity assertion is unavailable') from None
        # Databricks validates signature, expiry, issuer, audience and subject
        # against its customer-configured service principal federation policy.
        with httpx.Client(timeout=15, verify=DatabricksClient._ssl_context(), follow_redirects=False) as client:
            response = client.post(f'https://{self.host}/oidc/v1/token', data={
                'client_id': self.client_id,
                'grant_type': 'urn:ietf:params:oauth:grant-type:token-exchange',
                'subject_token_type': 'urn:ietf:params:oauth:token-type:jwt',
                'subject_token': assertion, 'scope': ' '.join(self.scopes),
            })
            response.raise_for_status()
            return response.json()


def organization_client(db, row, tenant_id=None) -> DatabricksClient:
    config = row.get('config') or {}
    host = workspace_host(config.get('host') or '')
    method = config.get('auth_method', 'pat')
    ref = row.get('secret_ref')
    if (not ref and method != 'workload_identity') or not config.get('warehouse_id'):
        raise OrganizationAuthError('Organization connection is incomplete')
    arguments = dict(host=host, warehouse_id=config['warehouse_id'],
                     genie_space_id=config.get('genie_space_id'),
                     catalog=config.get('catalog'), schema=config.get('schema'))
    if method == 'pat':
        return DatabricksClient(token=secret_value(db, ref), **arguments)
    if method == 'workload_identity':
        provider = FederatedTokenProvider(host, config.get('federation_profile_id'), tenant_id, config.get('oauth_scopes', ['sql']))
        return DatabricksClient(token=None, token_provider=provider, **arguments)
    if method != 'oauth_m2m':
        raise OrganizationAuthError('Unsupported organization authentication method')
    # Client ID and secret belong to the exact stored workspace. They are never
    # read from a global Databricks SDK profile or selected from another tenant.
    provider = OAuthTokenProvider(host, config.get('client_id') or '',
                                  lambda: secret_value(db, ref), config.get('oauth_scopes', ['sql']))
    return DatabricksClient(token=None, token_provider=provider, **arguments)
