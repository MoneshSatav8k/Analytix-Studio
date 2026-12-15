from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.routing import APIRoute
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from typing import Literal
from pydantic import BaseModel, Field, ConfigDict, field_validator
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session
from sqlalchemy import text
import json
import logging
import uuid

from app.database import get_db
from app.auth.dependencies import get_current_user, bearer_scheme
from app.services.tenant_resolver import TenantContext
from app.services.rbac import require_permission, require_tenant_admin
from app.services.metadata_onboarding import provision_metadata, get_metadata_status, MetadataOnboardingError
from app.services.data_source_resolver import get_databricks_client_for_tenant, DataSourceNotConfigured, SecretNotFound
from app.services.secret_store import get_secret_store, SecretStoreError
from app.services.audit import log_event
from app.services.connection_policy import personal_databricks_allowed
from app.services.semantic_schema_learning import refresh_semantics_after_schema_change

class SecretSafeConnectionRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()
        async def safe_handler(request):
            try:
                return await handler(request)
            except RequestValidationError:
                if request.url.path.startswith('/metadata/organization-connection'):
                    # Default validation bodies can echo an invalid secret.
                    return JSONResponse(status_code=422, content={'detail': 'Invalid connection settings. Check the required fields and authentication method.'}, headers={'Cache-Control': 'no-store'})
                raise
        return safe_handler

router = APIRouter(prefix="/metadata", tags=["metadata"], route_class=SecretSafeConnectionRoute)

@router.get("/status")
def status(ctx: TenantContext = Depends(get_current_user), db: Session = Depends(get_db)):
    return get_metadata_status(db, ctx.user_id)

@router.post("/provision")
def provision(
    force: bool = False,
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
    db: Session = Depends(get_db),
    creds: HTTPAuthorizationCredentials = Depends(bearer_scheme),
):
    try:
        result = provision_metadata(db, ctx.tenant_id, ctx.user_id, creds.credentials, force=force)
    except (MetadataOnboardingError, Exception) as exc:
        # Do not leak Databricks tokens or provider payloads.
        raise HTTPException(status_code=400, detail=str(exc)[:500])
    if result.get("schema_changed"):
        try:
            result["semantic_refresh"] = refresh_semantics_after_schema_change(
                db,
                approved_by=ctx.user_id,
            )
        except Exception as exc:
            # Metadata refresh remains successful even if semantic suggestion
            # refresh needs attention. Do not roll back the source registry.
            result["semantic_refresh"] = {
                "status": "needs_attention",
                "message": str(exc)[:300],
            }

    log_event(
        db,
        tenant_id=ctx.tenant_id,
        user_id=ctx.user_id,
        action="metadata.provisioned",
        details={
            "status": result.get("status"),
            "source_key": result.get("source_key"),
            "schema_changed": result.get("schema_changed"),
            "metadata_version": result.get("metadata_version"),
            "semantic_refresh": (
                result.get("semantic_refresh", {}).get("status")
                if isinstance(result.get("semantic_refresh"), dict)
                else None
            ),
        },
    )
    return result




logger = logging.getLogger(__name__)

class OrganizationConnectionInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    host: str = Field(min_length=3, max_length=255)
    warehouse_id: str = Field(min_length=3, max_length=128)
    pat: str | None = Field(default=None, min_length=8, max_length=16384)
    genie_space_id: str | None = Field(default=None, max_length=255)
    genie_enabled: bool = False
    auth_method: Literal['pat', 'oauth_m2m', 'workload_identity'] | None = None
    federation_profile_id: str | None = Field(default=None, min_length=1, max_length=128)
    client_id: str | None = Field(default=None, max_length=128)
    client_secret: str | None = Field(default=None, min_length=8, max_length=16384)
    oauth_scopes: list[Literal['sql', 'genie']] | None = Field(default=None, min_length=1, max_length=2)

    @field_validator('host', 'warehouse_id', 'pat', 'genie_space_id', 'client_id', 'client_secret', mode='before')
    @classmethod
    def strip_fields(cls, value):
        return value.strip() if isinstance(value, str) else value


class OrganizationGenieInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    enabled: bool
    # None preserves the configured Space; an explicit empty string clears it.
    space_id: str | None = Field(default=None, max_length=255)


@router.patch('/organization-connection/genie')
def configure_organization_genie(payload: OrganizationGenieInput, response: Response,
                                ctx: TenantContext = Depends(require_tenant_admin),
                                db: Session = Depends(get_db)):
    response.headers['Cache-Control'] = 'no-store'
    row = _organization_row(db)
    if not row:
        raise HTTPException(409, 'Configure the organization Databricks connection first')
    config = dict(row['config'] or {})
    if payload.space_id is not None:
        config['genie_space_id'] = payload.space_id.strip() or None
    if payload.enabled and not config.get('genie_space_id'):
        raise HTTPException(422, 'A Genie Space ID is required when enabling Genie')
    if payload.enabled and config.get('auth_method', 'pat') in ('oauth_m2m', 'workload_identity') and 'genie' not in config.get('oauth_scopes', ['sql']):
        raise HTTPException(422, 'Include the Genie API scope in the organization OAuth connection before enabling Genie')
    config['genie_enabled'] = payload.enabled
    db.execute(text('UPDATE data_source_connections SET config=CAST(:config AS JSONB) WHERE id=:id'),
               {'config': json.dumps(config), 'id': row['id']})
    db.commit()
    log_event(db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
              action='data_source.genie_policy_updated', details={'enabled': payload.enabled})
    return {'configured': True, 'credential_configured': bool(row['secret_ref'] or config.get('federation_profile_id')),
            'provider': 'databricks', 'genie_enabled': payload.enabled,
            'auth_method': config.get('auth_method', 'pat'),
            'client_id_configured': bool(config.get('client_id')),
            'oauth_scopes': config.get('oauth_scopes', []) if config.get('auth_method') in ('oauth_m2m', 'workload_identity') else [],
            'genie_configured': bool(config.get('genie_space_id'))}


def _organization_row(db: Session):
    return db.execute(text("""SELECT id, config, secret_ref FROM data_source_connections
        WHERE platform='databricks' AND is_active=true ORDER BY created_at DESC LIMIT 1""")).mappings().first()

class PersonalDatabricksPolicyInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    allowed: bool


@router.patch('/organization-connection/personal-policy')
def configure_personal_databricks_policy(payload: PersonalDatabricksPolicyInput, response: Response,
    ctx: TenantContext = Depends(require_tenant_admin), db: Session = Depends(get_db)):
    from app.services.connection_policy import policy_connections
    response.headers['Cache-Control'] = 'no-store'
    rows = policy_connections(db)
    if len(rows) != 1:
        raise HTTPException(409, 'Configure exactly one active organization Databricks connection before changing this policy')
    # Update just this JSON property, retaining concurrent Genie/connection edits.
    db.execute(text("UPDATE data_source_connections SET config=jsonb_set(config, '{allow_personal_databricks}', CAST(:allowed AS JSONB), true) WHERE id=:id"),
               {'allowed': json.dumps(payload.allowed), 'id': rows[0]['id']})
    db.commit()
    log_event(db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
              action='data_source.personal_databricks_policy_updated', details={'allowed': payload.allowed})
    return {'personal_databricks_allowed': payload.allowed}


@router.get('/organization-connection/federation-profiles')
def available_federation_profiles(response: Response, ctx: TenantContext = Depends(require_tenant_admin)):
    from app.services.organization_auth import federation_profiles, federation_profile, OrganizationAuthError
    response.headers['Cache-Control'] = 'no-store'
    try:
        available = []
        for profile_id in federation_profiles():
            try:
                federation_profile(profile_id, ctx.tenant_id)
                available.append({'id': profile_id})
            except OrganizationAuthError:
                continue
        return {'profiles': available}
    except OrganizationAuthError:
        raise HTTPException(503, 'Runtime identity configuration is unavailable') from None


@router.get('/organization-connection')
def organization_connection(response: Response, ctx: TenantContext = Depends(require_tenant_admin), db: Session = Depends(get_db)):
    response.headers['Cache-Control'] = 'no-store'
    row = _organization_row(db)
    # Never return the workspace host, IDs, or the credential reference.
    config = (row['config'] or {}) if row else {}
    return {'configured': bool(row), 'credential_configured': bool(row and (row['secret_ref'] or config.get('federation_profile_id'))),
            'provider': 'databricks', 'auth_method': config.get('auth_method', 'pat'),
            'personal_databricks_allowed': personal_databricks_allowed(db),
            'oauth_scopes': config.get('oauth_scopes', ['sql']) if config.get('auth_method') in ('oauth_m2m', 'workload_identity') else [],
            'client_id_configured': bool(config.get('client_id')),
            'genie_enabled': config.get('genie_enabled') is True,
            'genie_configured': bool(config.get('genie_space_id'))}

@router.put('/organization-connection')
def save_organization_connection(payload: OrganizationConnectionInput, response: Response,
    ctx: TenantContext = Depends(require_tenant_admin), db: Session = Depends(get_db)):
    response.headers['Cache-Control'] = 'no-store'
    from app.services.organization_auth import (
        workspace_host, oauth_scopes, secret_value, OAuthTokenProvider, OrganizationAuthError,
        FederatedTokenProvider, federation_profile,
    )
    import re
    try:
        host = workspace_host(payload.host)
    except OrganizationAuthError:
        raise HTTPException(422, 'Invalid Databricks workspace hostname') from None
    row = _organization_row(db)
    previous = dict(row['config'] or {}) if row else {}
    method = payload.auth_method or previous.get('auth_method', 'pat')
    old_method = previous.get('auth_method', 'pat')
    old_ref = row['secret_ref'] if row else None
    if method != 'workload_identity' and payload.federation_profile_id is not None:
        raise HTTPException(422, 'Runtime profiles require workload identity authentication')
    if method == 'workload_identity' and any(value is not None for value in (payload.pat, payload.client_secret, payload.client_id)):
        raise HTTPException(422, 'Runtime identity does not accept credentials or client IDs')
    if (method == 'oauth_m2m' and payload.pat is not None) or (method == 'pat' and any(
        value is not None for value in (payload.client_id, payload.client_secret, payload.oauth_scopes)
    )):
        raise HTTPException(422, 'Do not mix PAT and OAuth credentials')
    secret = payload.client_secret if method == 'oauth_m2m' else payload.pat
    client_id = (payload.client_id if payload.client_id is not None else previous.get('client_id')) if method == 'oauth_m2m' else None
    try:
        scopes = oauth_scopes(payload.oauth_scopes if payload.oauth_scopes is not None else previous.get('oauth_scopes', ['sql'])) if method in ('oauth_m2m', 'workload_identity') else []
    except OrganizationAuthError:
        raise HTTPException(422, 'OAuth scopes must include SQL') from None
    if method == 'oauth_m2m' and (not client_id or not re.fullmatch(r'[A-Za-z0-9-]{1,128}', client_id)):
        raise HTTPException(422, 'A Databricks service principal client ID is required')
    try:
        same_host = bool(row and workspace_host(previous.get('host', '')) == host)
    except OrganizationAuthError:
        same_host = False
    may_reuse = bool(old_ref and same_host and method == old_method and (method == 'pat' or client_id == previous.get('client_id')))
    if method == 'workload_identity':
        profile_id = payload.federation_profile_id or (previous.get('federation_profile_id') if old_method == method else None)
        try:
            profile = federation_profile(profile_id, ctx.tenant_id, host)
            FederatedTokenProvider(host, profile_id, ctx.tenant_id, scopes)()
        except OrganizationAuthError:
            raise HTTPException(422, 'Runtime identity validation failed; check tenant binding, trust policy and assertion delivery. Previous connection retained.') from None
        client_id = profile['client_id']
    if method != 'workload_identity' and not secret and not may_reuse:
        raise HTTPException(422, 'Provide a new credential when creating or changing the workspace, identity or authentication method')
    if payload.genie_enabled and (not payload.genie_space_id or (method in ('oauth_m2m', 'workload_identity') and 'genie' not in scopes)):
        raise HTTPException(422, 'Genie requires a Space and the Genie OAuth scope when using OAuth')
    if method == 'oauth_m2m':
        try:
            # Verify with the exact candidate identity before saving anything.
            OAuthTokenProvider(host, client_id, lambda: secret or secret_value(db, old_ref), scopes)()
        except OrganizationAuthError:
            raise HTTPException(422, 'OAuth validation failed. Check the Databricks OAuth secret, client ID, scopes and workspace access. The previous connection was retained.') from None
    store = None
    new_ref = None if method == 'workload_identity' else old_ref
    if secret:
        try:
            store = get_secret_store(db)
            new_ref = store.store('org-databricks', secret)
        except Exception:
            logger.error('Organization secret storage failed')
            raise HTTPException(503, 'Unable to store organization credential securely') from None
    config = dict(previous) if same_host else {}
    # This tenant policy survives workspace/identity changes. Missing means deny.
    config['allow_personal_databricks'] = previous.get('allow_personal_databricks') is True
    config.pop('client_id', None)
    config.pop('oauth_scopes', None)
    config.pop('federation_profile_id', None)
    config.update({'host': host, 'warehouse_id': payload.warehouse_id,
                   'auth_method': method, 'genie_enabled': payload.genie_enabled,
                   'genie_space_id': payload.genie_space_id or None})
    if method == 'workload_identity':
        config.update({'federation_profile_id': profile_id, 'oauth_scopes': scopes})
    if method == 'oauth_m2m':
        config.update({'client_id': client_id, 'oauth_scopes': scopes})
    try:
        if row:
            db.execute(text('UPDATE data_source_connections SET config=CAST(:config AS JSONB), secret_ref=:ref, is_active=true WHERE id=:id'),
                       {'config':json.dumps(config), 'ref':new_ref, 'id':row['id']})
        else:
            db.execute(text("INSERT INTO data_source_connections(platform,config,secret_ref,is_active) VALUES ('databricks',CAST(:config AS JSONB),:ref,true)"),
                       {'config':json.dumps(config), 'ref':new_ref})
        db.commit()
    except Exception:
        db.rollback()
        # A newly staged secret is safe to remove; the previous reference was
        # never retired. No credential or driver payload goes into the log.
        if store and new_ref != old_ref:
            try: store.delete(new_ref)
            except Exception: logger.error('Staged organization secret cleanup requires attention')
        raise HTTPException(500, 'Organization connection could not be saved; retry after checking service health') from None
    # Retire old storage ONLY after the new reference has committed. This does
    # not revoke credentials at Databricks: the customer controls that action.
    if old_ref and new_ref != old_ref and old_ref.startswith(('local:', 'azure-kv:')):
        try: (store or get_secret_store(db)).delete(old_ref)
        except Exception: logger.error('Previous organization secret cleanup requires attention')
    log_event(db, tenant_id=ctx.tenant_id, user_id=ctx.user_id, action='data_source.organization_configured',
              details={'platform':'databricks', 'auth_method':method, 'credential_replaced':bool(secret)})
    return {'configured': True, 'credential_configured': True, 'provider': 'databricks',
            'auth_method': method, 'client_id_configured': bool(client_id), 'oauth_scopes': scopes,
            'genie_enabled': payload.genie_enabled, 'genie_configured': bool(config['genie_space_id'])}

@router.post('/organization-connection/test')
def test_organization_connection(response: Response, ctx: TenantContext=Depends(require_tenant_admin),
                                 db: Session=Depends(get_db)):
    response.headers['Cache-Control'] = 'no-store'
    try:
        client = get_databricks_client_for_tenant(db,ctx.tenant_id)
        catalogs = client.list_catalogs().get('rows', [])
        return {'connected':True,'discoverable_catalog_count':len(catalogs)}
    except (DataSourceNotConfigured, SecretNotFound):
        raise HTTPException(409,'Organization connection or credential is not configured correctly')
    except Exception:
        logger.exception('Databricks organization connection test failed (do not log request secrets)')
        raise HTTPException(502,'Databricks connection test failed; check warehouse and source permissions')

@router.get('/managed-catalogs')
def managed_catalogs(ctx: TenantContext = Depends(require_permission('semantic:manage')), db: Session = Depends(get_db)):
    try:
        result = get_databricks_client_for_tenant(db, ctx.tenant_id).list_catalogs()
        return {'catalogs': [str(row[0]) for row in result.get('rows', []) if row]}
    except (DataSourceNotConfigured, SecretNotFound):
        raise HTTPException(status_code=409,detail='Organization Databricks connection is not configured. Set it up in Data Access.')
    except Exception:
        logger.exception('Organization catalog discovery failure (redacted)')
        raise HTTPException(status_code=502, detail='Databricks catalog discovery failed; test the organization connection.')

@router.get('/managed-schemas')
def managed_schemas(catalog: str, ctx: TenantContext = Depends(require_permission('semantic:manage')), db: Session = Depends(get_db)):
    if not catalog or len(catalog)>255:
        raise HTTPException(status_code=422, detail='Invalid catalog')
    try:
        client=get_databricks_client_for_tenant(db,ctx.tenant_id)
        if catalog.casefold() not in {str(r[0]).casefold() for r in client.list_catalogs().get('rows',[]) if r}:
            raise HTTPException(status_code=404, detail='Catalog is not accessible')
        result=client.list_schemas(catalog)
        return {'schemas':[str(r[0]) for r in result.get('rows',[]) if r]}
    except HTTPException: raise
    except Exception:
        raise HTTPException(status_code=502,detail='Could not discover schemas using tenant shared connection.')

@router.get('/managed-scopes')
def managed_scopes(ctx: TenantContext = Depends(require_permission('semantic:manage')), db: Session = Depends(get_db)):
    rows=db.execute(text("""SELECT id,catalog_name,schema_name,status,metadata_version,last_scanned_at
        FROM metadata_sources WHERE source_key='shared' ORDER BY catalog_name,schema_name""")).mappings().all()
    return {'scopes':[dict(r) for r in rows]}

class SchemaSelection(BaseModel):
    catalog: str = Field(min_length=1, max_length=255)
    schema_name: str = Field(min_length=1, max_length=255)

class OnboardSelected(BaseModel):
    selections: list[SchemaSelection] = Field(min_length=1, max_length=20)
    force: bool = False

@router.post('/onboard-selected')
def onboard_selected_schemas(
    payload: OnboardSelected,
    ctx: TenantContext = Depends(require_permission('semantic:manage')),
    db: Session = Depends(get_db),
):
    # Tenant admin uses only the tenant's shared connection; never a user's secret.
    # Each selected scope is rechecked against Databricks permissions by provision_metadata.
    seen=set()
    for s in payload.selections:
        key=(s.catalog.casefold(),s.schema_name.casefold())
        if key in seen: raise HTTPException(422,'Duplicate catalog/schema selection')
        seen.add(key)
    from app.services.metadata_onboarding import provision_metadata
    outcomes=[]
    for s in payload.selections:
        try:
            outcome=provision_metadata(db,ctx.tenant_id,user_id=None,
                force=payload.force,catalog_override=s.catalog,schema_override=s.schema_name)
            outcomes.append({'catalog':s.catalog,'schema':s.schema_name,'status':outcome.get('status'),'source_id':str(outcome.get('id',''))})
        except Exception:
            # Do not disclose sensitive provider failures or connection details to the UI.
            outcomes.append({'catalog':s.catalog,'schema':s.schema_name,'status':'failed','message':'Onboarding failed; inspect secure backend logs.'})
    log_event(db,tenant_id=ctx.tenant_id,user_id=ctx.user_id,action='metadata.scopes_onboarded',
              details={'scopes':len(outcomes),'succeeded':sum(o['status']=='ready' for o in outcomes)})
    return {'results':outcomes}
