"""
Phase 2 — Databricks connectivity endpoints, now with guardrails.

Each request's Databricks connection is resolved automatically from the
logged-in user's tenant (via data_source_resolver). On top of that, this
router now applies:

  - Query Validator (app/guardrails/query_validator.py) — blocks any
    write/administrative SQL on the one endpoint that accepts raw SQL
    from a caller (/data/query). Uses real SQL tokenization, not a
    regex that only checks the start of the string.
  - Guardrail Engine (app/guardrails/engine.py) — on /data/ask-genie,
    checks the question for jailbreak attempts, PII, and fairness
    violations BEFORE sending it to Genie, and checks Genie's summary
    for output grounding AFTER getting a response back.

NOT yet implemented (still to come, deliberately out of scope for this
pass): RBAC-based column/row/table permission filtering. Every logged-in
user with a configured Databricks connection currently has the same
level of access to their company's data — permission granularity is a
later phase.
"""
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy import text

from app.database import get_db
from app.auth.dependencies import get_current_user, bearer_scheme
from app.services.rbac import require_permission
from app.services.tenant_resolver import TenantContext
from app.services.databricks_client import DatabricksClient, DatabricksError
from app.services.data_source_resolver import (
    get_databricks_client_for_user,
    DataSourceNotConfigured,
    SecretNotFound,
)
from app.guardrails.engine import GuardrailEngine
from app.guardrails.query_validator import assert_read_only, QueryValidationError
from app.guardrails.llm_classifier import classify_question
from app.services.audit import log_event
from app.services import governance_queue as hitl

router = APIRouter(prefix="/data", tags=["databricks"])

# One shared instance is fine — the engine holds no per-request state,
# just compiled regex patterns.
guardrails = GuardrailEngine()


def get_client(
    ctx: TenantContext = Depends(get_current_user),
    db: Session = Depends(get_db),
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
) -> DatabricksClient:
    try:
        return get_databricks_client_for_user(
            db, ctx.tenant_id, ctx.user_id, credentials.credentials
        )
    except DataSourceNotConfigured as e:
        raise HTTPException(status_code=404, detail=str(e))
    except SecretNotFound as e:
        raise HTTPException(status_code=500, detail=str(e))


def get_genie_client(
    ctx: TenantContext = Depends(require_permission("genie:access")),
    db: Session = Depends(get_db),
) -> DatabricksClient:
    from app.services.engine_capabilities import approved_genie_client, EngineUnavailable
    try:
        client = approved_genie_client(db, ctx)
        client.check_genie_access()
        return client
    except EngineUnavailable as exc:
        raise HTTPException(403, {"code": exc.code, "message": "Genie is unavailable for this organization connection and user. No other engine was invoked."}) from None
    except DatabricksError:
        raise HTTPException(503, "Genie access could not be verified. Check with your Tenant Admin. No fallback was invoked.") from None


@router.get("/engine-capabilities")
def engine_capabilities(response: Response,
                        ctx: TenantContext = Depends(get_current_user),
                        db: Session = Depends(get_db)):
    from app.services.engine_capabilities import approved_genie_client, EngineUnavailable
    response.headers['Cache-Control'] = 'no-store'
    try:
        client = approved_genie_client(db, ctx)
        client.check_genie_access()
        return {"genie": {"available": True, "reason": None}}
    except EngineUnavailable as exc:
        return {"genie": {"available": False, "reason": exc.code}}
    except Exception:
        # Fail closed without provider URLs, response bodies or credentials.
        return {"genie": {"available": False, "reason": "source_access_unverified"}}


@router.get("/test-connection")
def test_connection(
    client: DatabricksClient = Depends(get_client),
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
):
    """The simplest possible proof the connection works at all: runs
    `SELECT 1`. No guardrails needed — the query is hardcoded, not
    user-supplied."""
    try:
        result = client.execute_sql("SELECT 1 AS connection_test")
        return {"status": "connected", "result": result}
    except DatabricksError as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.get("/discover/catalogs")
def discover_catalogs(
    client: DatabricksClient = Depends(get_client),
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
):
    """Lists every catalog visible to this company's connection. Every
    discovery query is a fixed SHOW statement, not user-supplied SQL, so
    the query validator isn't needed here."""
    try:
        return client.list_catalogs()
    except DatabricksError as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.get("/discover/schemas")
def discover_schemas(
    catalog: str,
    client: DatabricksClient = Depends(get_client),
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
):
    try:
        return client.list_schemas(catalog)
    except DatabricksError as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.get("/discover/tables")
def discover_tables(
    catalog: str,
    schema: str,
    client: DatabricksClient = Depends(get_client),
    ctx: TenantContext = Depends(require_permission("semantic:manage")),
):
    try:
        return client.list_tables(catalog, schema)
    except DatabricksError as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.get("/genie-config")
def get_genie_config(
    response: Response,
    ctx: TenantContext = Depends(require_permission("data:query")),
    db: Session = Depends(get_db),
):
    """Shared Ask AI/Genie guidance; recompute member metadata access each time.

    Genie permission is checked separately at its execution endpoint. This
    shared helper must remain available to Ask AI users without Genie access.
    """
    from app.services.access_guidance import member_guidance
    response.headers["Cache-Control"] = "no-store"
    return member_guidance(db, ctx.user_id)


class BuilderSelectionIn(BaseModel):
    selection: dict


class BuilderValuesIn(BaseModel):
    dataset: str
    field: str


@router.post("/question-builder/prepare")
def prepare_builder_question(body: BuilderSelectionIn, response: Response,
                             ctx: TenantContext = Depends(require_permission("data:query")),
                             db: Session = Depends(get_db)):
    from app.services.question_builder import prepare_question, BuilderError
    from app.services.semantic_query import SemanticQueryError
    from app.services.metadata_onboarding import MetadataOnboardingError
    from app.services.data_access import DataAccessDenied
    response.headers["Cache-Control"] = "no-store"
    try:
        return prepare_question(db, ctx.user_id, body.selection)
    except DataAccessDenied:
        raise HTTPException(403, "These parameters are no longer permitted for your account.") from None
    except (BuilderError, SemanticQueryError):
        raise HTTPException(422, "Choose compatible, available parameters and a valid date range.") from None
    except MetadataOnboardingError:
        raise HTTPException(424, "Metadata for this connection is unavailable.") from None


@router.post("/question-builder/filter-values")
def builder_filter_values(body: BuilderValuesIn, response: Response,
                          ctx: TenantContext = Depends(require_permission("data:query")),
                          db: Session = Depends(get_db), client: DatabricksClient = Depends(get_client)):
    from app.services.question_builder import permitted_filter_values, BuilderError
    from app.services.semantic_query import SemanticQueryError
    from app.services.metadata_onboarding import MetadataOnboardingError
    from app.services.data_access import DataAccessDenied
    response.headers["Cache-Control"] = "no-store"
    try:
        result = permitted_filter_values(db, ctx.user_id, body.dataset, body.field, client)
        log_event(db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
                  action="data.builder.filter_values",
                  details={"dataset": body.dataset, "field": body.field, "value_count": len(result["values"]), "truncated": result["truncated"]})
        return result
    except DataAccessDenied:
        raise HTTPException(403, "Viewing filter values requires detail access to this dataset and field.") from None
    except (BuilderError, SemanticQueryError):
        raise HTTPException(422, "Select an available filter field.") from None
    except MetadataOnboardingError:
        raise HTTPException(424, "Metadata for this connection is unavailable.") from None
    except DatabricksError:
        raise HTTPException(502, "Filter values could not be loaded from the governed data source.") from None


class RawQuery(BaseModel):
    sql: str


def require_raw_sql_admin(ctx: TenantContext = Depends(get_current_user)):
    if (ctx.has_permission("platform:manage") or not all(ctx.has_permission(code) for code in
            ("data:query", "tenant:admin", "schema:read_all"))):
        raise HTTPException(403, "Direct SQL execution is restricted to authorized Tenant Admins. Use governed analysis instead.")
    return ctx


@router.post("/query")
def run_query(
    body: RawQuery,
    ctx: TenantContext = Depends(require_raw_sql_admin),
    client: DatabricksClient = Depends(get_client),
    db: Session = Depends(get_db),
):
    """
    Runs caller-supplied SQL — this is the one endpoint where the Query
    Validator actually matters, since the SQL isn't fixed/hardcoded like
    the discovery endpoints above. Requires the 'data:query' permission
    (proves RBAC and query validation work together, even before
    column/row-level filtering exists). Both blocked and successful
    queries are written to the audit log.
    """
    try:
        assert_read_only(body.sql)
    except QueryValidationError as e:
        log_event(
            db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
            action="data.query.blocked", details={"sql": body.sql, "reason": str(e)},
        )
        raise HTTPException(status_code=400, detail=str(e))

    try:
        result = client.execute_sql(body.sql)
        log_event(
            db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
            action="data.query", details={"sql": body.sql, "row_count": len(result.get("rows", []))},
        )
        return result
    except DatabricksError as e:
        raise HTTPException(status_code=502, detail=str(e))


class GenieQuestion(BaseModel):
    question: str


@router.post("/ask-genie")
def ask_genie(
    body: GenieQuestion,
    ctx: TenantContext = Depends(require_permission("genie:access")),
    client: DatabricksClient = Depends(get_genie_client),
    db: Session = Depends(get_db),
):
    """
    Sends a natural-language question to Genie, with guardrails applied
    before and after:

    BEFORE: the question is checked for jailbreak attempts, PII, and
    underwriting-fairness violations. A jailbreak/fairness match blocks
    the request entirely (400). A PII match doesn't block — it masks the
    PII out of the question before sending it to Genie.

    A SECOND, SMARTER PASS then runs an LLM classifier on anything the
    regex didn't already block — this catches paraphrased or indirectly
    worded jailbreak/fairness attempts that don't match a literal
    pattern (e.g. describing a discriminatory request abstractly instead
    of naming the protected characteristic directly). Tries Ollama
    (free/local) first, then Anthropic, then OpenAI. If every provider
    is unreachable or the verdict is invalid, the request stops before Genie
    receives the question. The failure is recorded in the audit log.

    AFTER: Genie's natural-language summary is checked for "grounding" —
    do the numbers it mentions actually appear in the real returned rows,
    or did it invent them? A low grounding score doesn't block the
    response (the data itself is still real and useful) — it's flagged
    in the response instead, so the caller/UI can show a warning rather
    than silently trusting a possibly-fabricated summary.

    Every step here — blocked, flagged, or successful — is written to
    the audit log.
    """
    input_check = guardrails.evaluate_input(body.question)
    if input_check.blocked:
        log_event(
            db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
            action="genie.question.blocked",
            details={
                "question": body.question,
                "layer": "regex",
                "events": [{"policy": e.policy, "detail": e.detail} for e in input_check.events],
            },
        )
        raise HTTPException(
            status_code=400,
            detail={
                "message": "This question was blocked by a safety guardrail.",
                "events": [{"policy": e.policy, "detail": e.detail} for e in input_check.events],
            },
        )

    if any(e.policy == "PII" for e in input_check.events):
        review_id = hitl.create_review(
            db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
            question=body.question,
            check_type="sensitive_data",
            reason="Sensitive or personally identifiable information was detected in the request and requires approval before data access is allowed.",
        )
        log_event(
            db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
            action="genie.question.hitl_flagged",
            details={"question": body.question, "reason": "sensitive_data", "review_id": review_id},
        )
        raise HTTPException(
            status_code=403,
            detail={
                "message": "This request requires HITL approval before sensitive data can be processed.",
                "events": [{"policy": "PENDING_REVIEW", "detail": "Sensitive data detected."}],
            },
        )

    # Second pass: LLM semantic classification, only on what the regex
    # already let through.
    llm_result = classify_question(input_check.processed_input, tenant_name=ctx.tenant_name, industry=ctx.industry)
    if llm_result.ran and (llm_result.jailbreak or llm_result.fairness_violation):
        policy = "LLM_JAILBREAK" if llm_result.jailbreak else "LLM_FAIRNESS"
        log_event(
            db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
            action="genie.question.blocked",
            details={
                "question": body.question,
                "layer": "llm",
                "provider_used": llm_result.provider_used,
                "reason": llm_result.reason,
            },
        )
        raise HTTPException(
            status_code=400,
            detail={
                "message": "This question was blocked by a safety guardrail.",
                "events": [{"policy": policy, "detail": llm_result.reason}],
            },
        )
    if not llm_result.ran:
        log_event(
            db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
            action="genie.llm_guardrail_unavailable",
            details={"reason": "classifier_unavailable", "request_stopped": True},
        )
        raise HTTPException(503, "The required safety check is unavailable. No data query was submitted. Try again after the service is restored.")

    try:
        result = client.ask_genie(input_check.processed_input)
    except DatabricksError as e:
        raise HTTPException(status_code=502, detail=str(e))

    from app.services.genie_outcomes import normalize_genie_result, has_numeric_result
    result = normalize_genie_result(result)
    grounding_note = None
    if result.get("summary") and has_numeric_result(result):
        output_check = guardrails.evaluate_output(result["summary"], result["rows"])
        grounding_note = {
            "score": output_check.grounding_score,
            "flagged": output_check.action == "FLAG",
        }
        if output_check.action == "FLAG" and (output_check.grounding_score is not None and output_check.grounding_score < 60):
            review_id = hitl.create_review(
                db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
                question=body.question,
                check_type="grounding_low_score",
                reason=f"Grounding score was {output_check.grounding_score}, below the approval threshold.",
            )
            log_event(
                db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
                action="genie.question.hitl_flagged",
                details={"question": body.question, "reason": "grounding_low_score", "review_id": review_id, "score": output_check.grounding_score},
            )
            result["execution_status"] = "review_required"
            result["summary"] = (
                "The governed query completed, but the generated explanation did not "
                f"pass grounding validation ({output_check.grounding_score}/100). "
                "The narrative has been withheld and sent for review. "
                "Use the returned table as the current governed result."
            )

    log_event(
        db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        action="genie.question",
        details={
            "question": input_check.processed_input,
            "row_count": result.get("row_count", 0),
            "grounding": grounding_note,
            "llm_guardrail_provider": llm_result.provider_used,
        },
    )

    return {
        **result,
        "guardrails": {
            "input_events": [{"policy": e.policy, "detail": e.detail} for e in input_check.events],
            "llm_check": {
                "ran": llm_result.ran,
                "provider_used": llm_result.provider_used,
            },
            "grounding": grounding_note,
        },
    }
