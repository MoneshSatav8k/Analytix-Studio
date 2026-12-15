"""Read-only KPI suggestions and tenant-local review workflow."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session
from app.database import get_db
from app.services.rbac import require_permission
from app.services.tenant_resolver import TenantContext
from app.services.audit import log_event
from app.services.kpi_discovery import propose_insurance_kpis

router=APIRouter(prefix='/kpi-discovery', tags=['kpi-discovery'])

class Review(BaseModel):
    decision: str
    notes: str = Field(min_length=8, max_length=2000)

@router.get('/suggestions')
def suggestions(ctx: TenantContext=Depends(require_permission('semantic:manage')), db:Session=Depends(get_db)):
    if ctx.industry.lower().strip() != 'insurance':
        return {'suggestions':[], 'message':'Insurance template only; no proposals for this tenant industry.'}
    return {'suggestions':propose_insurance_kpis(db)}

@router.get('/reviews')
def reviews(ctx: TenantContext=Depends(require_permission('semantic:manage')), db:Session=Depends(get_db)):
    return {'reviews':[dict(r) for r in db.execute(text("SELECT proposal_key, decision, notes, reviewed_at FROM kpi_candidate_reviews ORDER BY reviewed_at DESC LIMIT 100")).mappings().all()]}

@router.post('/suggestions/{key}/review')
def review(key:str, body:Review, ctx: TenantContext=Depends(require_permission('semantic:manage')), db:Session=Depends(get_db)):
    if body.decision not in ('accept_for_validation','reject'):
        raise HTTPException(422,'Use accept_for_validation or reject')
    available={x['key'] for x in propose_insurance_kpis(db)} if ctx.industry.lower().strip()=='insurance' else set()
    if key not in available: raise HTTPException(404,'Candidate no longer available; refresh discovery')
    db.execute(text("""INSERT INTO kpi_candidate_reviews (proposal_key,decision,notes,reviewed_by)
                       VALUES (:key,:decision,:notes,:by)"""),{'key':key,'decision':body.decision,'notes':body.notes,'by':ctx.user_id})
    log_event(db,tenant_id=ctx.tenant_id,user_id=ctx.user_id,action='kpi.candidate_reviewed',details={'candidate':key,'decision':body.decision})
    return {'key':key,'decision':body.decision,'published':False,'message':'Recorded for independent business validation; not published to AI.'}

# Candidate certification is separate from review submissions. All records live in
# the resolved tenant database. A certification is NOT a claim that any physical
# SQL has been executed, or that Ask AI/Genie has started using the metric.
import hashlib
import json
from typing import Literal
from fastapi import status

class CertificationDecision(BaseModel):
    decision: Literal['certify', 'request_changes', 'reject']
    notes: str = Field(min_length=12, max_length=4000)
    # Each flag is a recorded human attestation, not an automated check.
    confirmed_population_period: bool = False
    confirmed_join_grain: bool = False
    confirmed_units: bool = False
    confirmed_reconciliation: bool = False

class Revocation(BaseModel):
    reason: str = Field(min_length=12, max_length=4000)

def _tenant_admin(ctx: TenantContext):
    if 'Tenant Admin' not in ctx.roles or not ctx.has_permission('semantic:manage'):
        raise HTTPException(status.HTTP_403_FORBIDDEN, 'Tenant Admin is required for KPI certification')

def _proposal(db: Session, key: str, industry: str):
    rows = propose_insurance_kpis(db) if industry.lower().strip() == 'insurance' else []
    return next((x for x in rows if x['key'] == key), None)

def _digest(candidate: dict) -> str:
    source = {k:candidate[k] for k in ('key','formula_description','candidate_fields')}
    return hashlib.sha256(json.dumps(source, sort_keys=True, default=str).encode()).hexdigest()

@router.get('/certifications')
def certifications(ctx: TenantContext=Depends(require_permission('semantic:manage')), db:Session=Depends(get_db)):
    rows = db.execute(text("""SELECT id, proposal_key, version, status, display_name,
          formula_description, candidate_fields, mapping_sha256, evidence, decision_note,
          certified_by, certified_at, revoked_by, revoked_at, revoke_reason
          FROM public.kpi_certifications ORDER BY certified_at DESC LIMIT 200""")).mappings().all()
    return {'certifications':[dict(r) for r in rows]}

@router.get('/validation/{key}')
def validation(key:str, ctx: TenantContext=Depends(require_permission('semantic:manage')), db:Session=Depends(get_db)):
    candidate = _proposal(db,key,ctx.industry)
    if candidate is None: raise HTTPException(404,'Candidate missing from current authorized metadata')
    latest = db.execute(text("""SELECT decision, notes, reviewed_at FROM public.kpi_candidate_reviews
       WHERE proposal_key=:key ORDER BY reviewed_at DESC LIMIT 1"""),{'key':key}).mappings().first()
    fields = candidate['candidate_fields']
    checks = {'fields_discovered':all(bool(v.get('source_id') and v.get('column') and v.get('table')) for v in fields.values()),
              'nonempty_denominator_field':len(fields)>=2,
              'matching_catalog':len({v.get('catalog') for v in fields.values()})==1,
              'matching_schema':len({(v.get('catalog'),v.get('schema')) for v in fields.values()})==1}
    # Merely sharing catalog/schema is NOT proof of compatible aggregation grain.
    return {'key':key,'candidate':candidate,'mapping_sha256':_digest(candidate),
            'automated_metadata_checks':checks,
            'not_automatically_verified':['join_keys_and_grain','business_population','time_window',
                                          'units','zero_denominator','data_reconciliation'],
            'latest_review':dict(latest) if latest else None}

@router.post('/validation/{key}/decision')
def certification_decision(key:str, body:CertificationDecision,
          ctx: TenantContext=Depends(require_permission('semantic:manage')), db:Session=Depends(get_db)):
    _tenant_admin(ctx)
    candidate=_proposal(db,key,ctx.industry)
    if candidate is None: raise HTTPException(404,'Candidate missing from current authorized metadata')
    review=db.execute(text("""SELECT decision FROM public.kpi_candidate_reviews
        WHERE proposal_key=:key ORDER BY reviewed_at DESC LIMIT 1"""),{'key':key}).scalar()
    if review != 'accept_for_validation':
        raise HTTPException(409,'Candidate must first be accepted for validation')
    fields=candidate['candidate_fields']
    if body.decision == 'certify':
        if not all((body.confirmed_population_period, body.confirmed_join_grain,
                    body.confirmed_units, body.confirmed_reconciliation)):
            raise HTTPException(422,'All four validation confirmations are required for certification')
        if not all(v.get('source_id') and v.get('column') and v.get('table') for v in fields.values()):
            raise HTTPException(409,'Metadata mapping is incomplete')
    # Serialize competing decisions for a given candidate in one tenant.
    db.execute(text('SELECT pg_advisory_xact_lock(hashtext(:key))'),{'key':key})
    active=db.execute(text("""SELECT id FROM public.kpi_certifications
         WHERE proposal_key=:key AND status='certified' FOR UPDATE"""),{'key':key}).scalar()
    if active:
        raise HTTPException(409,'An active certification already exists; revoke it before recertification')
    evidence={'human_confirmations':{'population_period':body.confirmed_population_period,
              'join_grain':body.confirmed_join_grain, 'units':body.confirmed_units,
              'reconciliation':body.confirmed_reconciliation},
              'evidence_type':'tenant_admin_attestation', 'automated_sql_executed':False}
    if body.decision == 'certify':
        version=db.execute(text("""SELECT COALESCE(MAX(version),0)+1 FROM public.kpi_certifications
            WHERE proposal_key=:key"""),{'key':key}).scalar()
        db.execute(text("""INSERT INTO public.kpi_certifications
            (proposal_key, version, status, display_name, formula_description,
             candidate_fields, mapping_sha256, evidence, decision_note, certified_by)
            VALUES (:key,:version,'certified',:name,:formula,CAST(:fields AS jsonb),:sha,
                    CAST(:evidence AS jsonb),:note,:by)"""),
            {'key':key,'version':version,'name':candidate['name'],
             'formula':candidate['formula_description'],'fields':json.dumps(fields),
             'sha':_digest(candidate),'evidence':json.dumps(evidence),
             'note':body.notes,'by':ctx.user_id})
    db.execute(text("""INSERT INTO public.kpi_certification_decisions
       (proposal_key, decision, notes, mapping_sha256, actor_id, evidence)
       VALUES (:key,:decision,:notes,:sha,:actor,CAST(:evidence AS jsonb))"""),
       {'key':key,'decision':body.decision,'notes':body.notes,'sha':_digest(candidate),
        'actor':ctx.user_id,'evidence':json.dumps(evidence)})
    # Separate audit event: the review decision remains unchanged.
    log_event(db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
              action='kpi.certification_decision', details={'key':key,'decision':body.decision,
                        'mapping_sha256':_digest(candidate),'version':version if body.decision=='certify' else None})
    return {'key':key,'decision':body.decision,'certified':body.decision=='certify',
            'version':version if body.decision=='certify' else None,
            'usage_enabled':False,
            'message':'Registry updated; Ask AI / Genie query enforcement is not integrated yet.'}

@router.post('/certifications/{key}/revoke')
def revoke_certification(key:str, body:Revocation,
       ctx:TenantContext=Depends(require_permission('semantic:manage')), db:Session=Depends(get_db)):
    _tenant_admin(ctx)
    result=db.execute(text("""UPDATE public.kpi_certifications SET status='revoked',
        revoked_by=:by,revoked_at=now(),revoke_reason=:reason
        WHERE proposal_key=:key AND status='certified' RETURNING id"""),
        {'key':key,'by':ctx.user_id,'reason':body.reason}).scalar()
    if not result: raise HTTPException(404,'No active certification')
    log_event(db,tenant_id=ctx.tenant_id,user_id=ctx.user_id,action='kpi.certification_revoked',details={'key':key})
    return {'key':key,'status':'revoked'}
