"""
Governance
===========
Read/decision surface for the guardrail proxy layer that sits between
this app and any LLM/Databricks call (guardrails/engine.py +
llm_classifier.py, invoked from chat.py before anything is answered or
queried). Three things live here:

  1. A recent-activity feed of guardrail decisions (blocks, flags) —
     pulled from audit_log, since every guardrail decision already gets
     logged there via log_event(). This endpoint doesn't duplicate that
     data anywhere; it's just a tenant-scoped, governance-relevant view
     of it, filtered to the guardrail-related action names.
  2. The HITL (human-in-the-loop) queue — borderline cases that weren't
     confidently allowed OR confidently blocked, and need an actual
     person to decide. See services/governance_queue.py and
     add_governance_hitl.sql for how a case ends up here. Supports a
     third "hold" outcome alongside approve/reject, and can be filtered
     to one user's own history.
  3. A safe, high-level summary of which guardrail categories are
     active — counts and descriptions only, NEVER the actual detection
     patterns themselves (exposing those would help someone craft text
     specifically designed to slip past them).

Members can read only their own review history. Tenant-wide visibility requires
'audit:view' or 'governance:manage'; recording decisions requires the latter.
Reviewers cannot decide their own requests. Physical tenant database routing
is enforced by get_db; the platform console has no member-history endpoint.
Approval records a decision and does not execute or authorize a data query.
"""
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy import text

from app.database import get_db
from app.services.tenant_resolver import TenantContext
from app.services.rbac import require_permission, require_tenant_member
from app.services import governance_queue as hitl
from app.services.audit import log_event
from app.guardrails.engine import PII_PATTERNS, JB_PATTERNS, FAIRNESS_PATTERNS, GuardrailEngine

router = APIRouter(prefix="/governance", tags=["governance"])

# Action names written by guardrail decisions elsewhere in the app
# (chat.py, and the Genie path if/when it logs the same way) — kept as an
# explicit allowlist here rather than "everything in audit_log" so this
# feed stays focused on guardrail/governance events specifically, not
# every audit entry (logins, pins, credential changes, etc.).
GUARDRAIL_ACTIONS = (
    "chat.message.blocked",
    "chat.message.hitl_flagged",
    "chat.llm_guardrail_unavailable",
    "chat.llm_unavailable",
)

VALID_DECISIONS = ("approved", "rejected", "hold")


class DecisionRequest(BaseModel):
    decision: str  # "approved" | "rejected" | "hold"
    note: str | None = None


def require_review_visibility(ctx: TenantContext = Depends(require_tenant_member)):
    if not (ctx.has_permission("audit:view") or ctx.has_permission("governance:manage")):
        raise HTTPException(403, "Review queue visibility is not permitted.")
    return ctx


@router.get("/my-reviews")
def my_reviews(response: Response, ctx: TenantContext = Depends(require_tenant_member),
               db: Session = Depends(get_db), status: str | None = None):
    response.headers["Cache-Control"] = "no-store"
    if status is not None and status not in (*VALID_DECISIONS, "pending"):
        raise HTTPException(422, "Choose a valid review status.")
    rows = hitl.list_reviews(db, tenant_id=ctx.tenant_id, user_id=ctx.user_id, status=status)
    masker = GuardrailEngine()
    # Member view excludes internal classifier reasons and other users' details.
    return [{"id": row["id"], "question": masker.mask_pii(str(row["question"])).text,
             "status": row["status"], "created_at": row["created_at"],
             "reviewed_at": row["reviewed_at"],
             "decision_note": masker.mask_pii(str(row["decision_note"])).text if row.get("decision_note") else None}
            for row in rows]


@router.get("/activity")
def get_guardrail_activity(
    ctx: TenantContext = Depends(require_permission("audit:view")),
    db: Session = Depends(get_db),
    limit: int = 100,
):
    placeholders = ", ".join(f":a{i}" for i in range(len(GUARDRAIL_ACTIONS)))
    params = {f"a{i}": action for i, action in enumerate(GUARDRAIL_ACTIONS)}
    params["limit"] = min(limit, 200)
    rows = db.execute(
        text(
            f"SELECT id, user_id, action, details, created_at FROM audit_log "
            f"WHERE action IN ({placeholders}) ORDER BY created_at DESC LIMIT :limit"
        ),
        params,
    ).mappings().all()
    return [dict(r) for r in rows]


@router.get("/guardrails-info")
def get_guardrails_info(
    ctx: TenantContext = Depends(require_permission("audit:view")),
):
    """
    A safe, high-level answer to "which guardrails are actually running
    on my questions?" — deliberately reports category names, counts, and
    plain-language descriptions only. NEVER returns the actual regex
    patterns from guardrails/engine.py: showing someone exactly which
    phrasings trigger jailbreak detection would hand them a recipe for
    evading it, which defeats the entire point of this feature existing.
    """
    return [
        {
            "name": "Jailbreak / prompt-injection detection",
            "stage": "before your question is sent to the AI",
            "description": "Blocks attempts to make the AI ignore its safety rules or pretend to be unrestricted.",
            "pattern_count": len(JB_PATTERNS),
        },
        {
            "name": "Personally Identifiable Information (PII) masking",
            "stage": "before your question is sent to the AI",
            "description": "Automatically masks things like SSNs, emails, phone numbers, and card numbers in your question before the AI ever sees them — the question still gets answered, just without the sensitive detail.",
            "pattern_count": len(PII_PATTERNS),
        },
        {
            "name": "Fairness / discriminatory-pattern detection",
            "stage": "before your question is sent to the AI",
            "description": "Blocks questions that ask for decisions based on protected characteristics instead of legitimate business criteria.",
            "pattern_count": len(FAIRNESS_PATTERNS),
        },
        {
            "name": "Off-topic / scope detection",
            "stage": "before your question is sent to the AI (second-pass AI check)",
            "description": "A second, smarter check catches reworded attempts at the above, and questions unrelated to your company's business data.",
        },
        {
            "name": "Output grounding",
            "stage": "after the AI answers, before you see the result",
            "description": "Checks that every number in the AI's answer actually appears in the real data returned — flags it if the AI invented a figure.",
        },
    ]


@router.get("/hitl")
def list_hitl_queue(
    ctx: TenantContext = Depends(require_review_visibility),
    db: Session = Depends(get_db),
    status: str | None = None,
    user_id: str | None = None,
):
    if status is not None and status not in (*VALID_DECISIONS, "pending"):
        raise HTTPException(422, "Choose a valid review status.")
    return hitl.list_reviews(db, tenant_id=ctx.tenant_id, status=status, user_id=user_id)


@router.post("/hitl/{review_id}/decision")
def decide_hitl_case(
    review_id: str,
    body: DecisionRequest,
    ctx: TenantContext = Depends(require_permission("governance:manage")),
    db: Session = Depends(get_db),
):
    if body.decision not in VALID_DECISIONS:
        raise HTTPException(status_code=400, detail=f"decision must be one of {VALID_DECISIONS}")

    if ctx.has_permission("platform:manage"):
        raise HTTPException(403, "Customer reviews must be handled within the customer tenant.")
    note = (body.note or "").strip()
    if not 8 <= len(note) <= 1000:
        raise HTTPException(422, "Enter a review note between 8 and 1000 characters.")
    result = hitl.decide_review(db, review_id, ctx.user_id, body.decision, note)
    if result is None:
        raise HTTPException(status_code=404, detail="No eligible pending or held review was found. You cannot review your own request.")

    log_event(
        db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        action="governance.hitl_decision",
        details={"review_id": review_id, "decision": body.decision, "note": note},
    )
    return result
