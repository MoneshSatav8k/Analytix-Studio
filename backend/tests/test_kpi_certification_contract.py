import pytest
from fastapi import HTTPException
from app.routers.kpi_discovery import _digest, _tenant_admin, CertificationDecision
from app.services.tenant_resolver import TenantContext


def context(role):
    return TenantContext(user_id='00000000-0000-0000-0000-000000000001',
        display_name='Reviewer',email='review@example.invalid',
        tenant_id='00000000-0000-0000-0000-000000000002', schema_name='public',
        tenant_name='Example', industry='insurance', roles=[role],
        permissions=['semantic:manage'])


def test_only_tenant_admin_can_certify():
    _tenant_admin(context('Tenant Admin'))
    with pytest.raises(HTTPException) as err:
        _tenant_admin(context('Analyst'))
    assert err.value.status_code == 403


def test_fingerprint_detects_mapping_changes():
    original={'key':'claim_frequency','formula_description':'count / exposure',
              'candidate_fields':{'count':{'table':'a','column':'claims'}}}
    changed={**original, 'candidate_fields':{'count':{'table':'b','column':'claims'}}}
    assert _digest(original) == _digest(original)
    assert _digest(original) != _digest(changed)


def test_certification_requires_notes():
    with pytest.raises(Exception):
        CertificationDecision(decision='certify',notes='short')
