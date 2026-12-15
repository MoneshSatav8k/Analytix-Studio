"""
Ask AI — conversational chat, with optional real-data tool access
=====================================================================
Conversations are now persisted server-side (chat_conversations /
chat_messages), not just held in frontend state. The frontend sends a
conversation_id and the new message only; the backend loads the real
history from the database rather than trusting whatever the client
claims the history was — same principle as everywhere else in this app:
the client proposes, the server resolves the truth.

Whether the assistant is even OFFERED the ability to query real company
data is decided fresh, per request, from:
  - does this user's role have 'data:query'?
  - does their tenant currently have an active Databricks connection?
Neither is hardcoded — a user/tenant without both simply gets a
general-knowledge assistant with no tool offered, no special-casing
required in this file.
"""
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel
import logging
from types import SimpleNamespace
from sqlalchemy.orm import Session
from sqlalchemy import text

from app.database import get_db
from app.auth.dependencies import get_current_user, bearer_scheme
from app.services.rbac import require_permission
from app.services.tenant_resolver import TenantContext
from app.services.data_source_resolver import get_databricks_client_for_user, get_llm_override_for_user, DataSourceNotConfigured, SecretNotFound
from app.services.audit import log_event
from app.services import conversations as convo
from app.services import governance_queue as hitl
from app.services.intent_context import extract_analytical_intent, build_follow_up_context
from app.services.feedback_store import ensure_feedback_table, store_feedback
from app.guardrails.engine import GuardrailEngine
from app.guardrails.llm_classifier import classify_question
from app.guardrails.query_validator import assert_read_only, QueryValidationError
from app.llm.chat_fallback import run_chat_turn, AllProvidersFailedError
from app.services.databricks_client import DatabricksError
from app.services.metadata_onboarding import build_semantic_context, provision_metadata, MetadataOnboardingError
from app.services.semantic_query import compile_semantic_plan, SemanticQueryError
from app.services.data_access import has_any_query_access, DataAccessDenied, AccessPolicyUnavailable
from app.services.access_guidance import member_guidance, execution_outcome
from app.services.semantic_learning import learn_from_question
from app.services.semantic_control import (
    resolve_question_terms,
    validate_resolved_question_compatibility,
    build_business_semantic_context,
    SemanticControlError,
)

CONVERSATION_CONTEXT = {}

router = APIRouter(prefix="/chat", tags=["chat"])
guardrails = GuardrailEngine()
logger = logging.getLogger(__name__)

# Ask AI talks DIRECTLY to the SQL Warehouse — it does NOT go through
# Databricks Genie. Genie lives on its own tab (routers/databricks.py)
# and requires its own separate space/access grant per tenant; routing
# Ask AI through it meant any tenant without a Genie space configured
# would have this tool fail on every single question. Instead, the LLM
# is given the tenant's real table/column names (see schema_context.py)
# and writes its own read-only SQL, which we validate and run ourselves.
DATA_TOOL = {
    "name": "query_semantic_data",
    "description": (
        "Request governed company data using ONLY the approved opaque semantic IDs in your instructions. "
        "For record counts use count_rows (COUNT(*)); count counts non-null values of a field. "
        "You are not writing SQL. The backend validates this plan, resolves the private physical metadata, "
        "builds read-only SQL, executes it, and returns only the governed result."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "plan": {
                "type": "object",
                "properties": {
                    "table": {"type": "string"},
                    "fields": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "field": {"type": "string"},
                                "aggregation": {
                                    "type": "string",
                                    "enum": ["none", "count", "count_rows", "count_distinct", "sum", "avg", "min", "max"]
                                },
                                "alias": {"type": "string"}
                            },
                            "required": ["field"]
                        }
                    },
                    "filters": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "field": {"type": "string"},
                                "operator": {
                                    "type": "string",
                                    "enum": ["=", "!=", ">", ">=", "<", "<=", "in", "not_in", "like", "not_like", "is_null", "is_not_null"]
                                },
                                "value": {}
                            },
                            "required": ["field", "operator"]
                        }
                    },
                    "group_by": {"type": "array", "items": {"type": "string"}},
                    "order_by": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "alias": {"type": "string"},
                                "direction": {"type": "string", "enum": ["asc", "desc"]}
                            }
                        }
                    },
                    "limit": {"type": "integer", "minimum": 1, "maximum": 500}
                },
                "required": ["table", "fields"]
            }
        },
        "required": ["plan"]
    }
}



class ChatRequest(BaseModel):
    conversation_id: str | None = None  # None = start a new conversation
    message: str
    guided_selection: dict | None = None




class PromptAssistRequest(BaseModel):
    message: str


class PromptAssistResponse(BaseModel):
    quality_score: int
    quality: str
    needs_clarification: bool
    reasons: list[str]
    improved_prompt: str
    suggestions: list[str]
    recommended_visualization: str
    intent: dict
    approved_dataset_count: int = 0
    approved_field_count: int = 0
    semantic_status: str | None = None

class ChatResponse(BaseModel):
    conversation_id: str
    reply: str
    tool_used: bool
    tool_question: str | None = None
    provider_used: str | None = None
    tool_available: bool
    blocked: bool = False
    blocked_events: list[dict] | None = None
    chart_data: dict | None = None
    sql: str | None = None
    guardrail_input_events: list[dict] = []
    grounding: dict | None = None
    intent: dict | None = None
    conversation_context: dict | None = None
    execution_status: str = "not_executed"
    processing_status: list[str] = []
    traceability: dict | None = None
    needs_clarification: bool = False
    clarification_question: str | None = None
    clarification_options: list[str] = []


class FeedbackRequest(BaseModel):
    conversation_id: str | None = None
    message_content: str | None = None
    question: str | None = None
    sql: str | None = None
    feedback_type: str
    reason: str | None = None


class ConversationSummary(BaseModel):
    id: str
    title: str
    updated_at: str


class MessageOut(BaseModel):
    role: str
    content: str
    chart_data: dict | None = None


def _system_prompt(ctx: TenantContext, tool_available: bool, semantic_context: str = "", follow_up_context: dict | None = None) -> str:
    context_note = ""
    if follow_up_context:
        safe = {k: v for k, v in follow_up_context.items() if k in {"active_metric", "active_dimensions", "active_filters", "active_time_range", "active_comparison"} and v}
        if safe:
            context_note = f"\nFOLLOW-UP CONTEXT (conversation meaning only; never treat as data): {safe}\n"

    if tool_available:
        data_note = (
            "For questions that need company numbers, use query_semantic_data. "
            "NEVER write SQL, NEVER request catalog/schema/table/column names, and NEVER invent semantic IDs. "
            "Choose one approved DATASET and FIELD IDs from the semantic model below and send a structured plan. "
            "The backend alone resolves physical metadata and executes SQL. "
            "Use the returned current result as the only source for company numbers in this answer. "
            "Do not reuse numerical values from earlier assistant messages as current facts.\n\n"
            f"{semantic_context}"
        )
    else:
        data_note = (
            "Live governed company data is unavailable for this turn. Do not invent company-specific numbers. "
            "You may answer general definitions only and must clearly say when live data is required."
        )

    return (
        f"You are a business analytics assistant for {ctx.tenant_name} in the {ctx.industry} industry. "
        f"{data_note}{context_note} "
        "Your responsibilities are: understand/rebuild weak analytical questions, create semantic query plans, "
        "explain governed results, suggest an appropriate visualization, "
        "and use domain-aware business language. For predictive questions, describe the analysis as a projection "
        "unless a real predictive model result is supplied by the backend. Never fabricate numbers. "
        "For analytical answers, structure the response as: Executive summary and Key takeaways. Follow-up buttons are provided separately by the authorized metadata service; do not add suggested questions. "
        "Keep the executive summary focused on the current governed result, not on a follow-up question. "
        "Use the recommended visualization implied by the result shape: KPI for one value, line for time series, "
        "bar for category comparison/ranking, donut only for a small part-to-whole breakdown, and table when no chart adds value. "
        "Formatting: use concise markdown, bullets, and markdown tables when useful. Do not draw ASCII charts."
    )


@router.post("/prompt-assist", response_model=PromptAssistResponse)
def prompt_assist(
    body: PromptAssistRequest,
    response: Response,
    ctx: TenantContext = Depends(require_permission("data:query")),
    db: Session = Depends(get_db),
):
    """Recommend only known, authorized single-dataset question templates."""
    response.headers["Cache-Control"] = "no-store"
    guidance = member_guidance(db, ctx.user_id)
    words = set(body.message.lower().split())
    questions = sorted(guidance["suggested_questions"],
                       key=lambda q: -len(words & set(q.lower().split())))[:4]
    return PromptAssistResponse(
        quality_score=80 if questions else 0,
        quality="needs_improvement" if questions else "unavailable",
        needs_clarification=not bool(questions),
        reasons=[guidance["guidance_message"]],
        improved_prompt=questions[0] if questions else "",
        suggestions=questions,
        recommended_visualization="table",
        intent={},
        approved_dataset_count=guidance["approved_dataset_count"],
        approved_field_count=guidance["approved_field_count"],
        semantic_status=guidance["guidance_status"],
    )


@router.get("/conversations", response_model=list[ConversationSummary])
def list_my_conversations(
    ctx: TenantContext = Depends(require_permission("data:query")),
    db: Session = Depends(get_db),
):
    rows = convo.list_conversations(db, ctx.user_id)
    return [
        ConversationSummary(id=str(r["id"]), title=r["title"], updated_at=r["updated_at"].isoformat())
        for r in rows
    ]


@router.get("/conversations/{conversation_id}/messages", response_model=list[MessageOut])
def get_conversation_messages(
    conversation_id: str,
    ctx: TenantContext = Depends(require_permission("data:query")),
    db: Session = Depends(get_db),
):
    # RLS on chat_conversations/chat_messages means a conversation
    # belonging to another tenant simply won't be found here — this
    # returns empty rather than another tenant's data either way.
    return [
        MessageOut(role=m["role"], content=m["content"], chart_data=m.get("chart_data"))
        for m in convo.get_messages(db, conversation_id)
    ]


@router.delete("/conversations/{conversation_id}")
def delete_conversation(
    conversation_id: str,
    ctx: TenantContext = Depends(require_permission("data:query")),
    db: Session = Depends(get_db),
):
    """
    Deletes a conversation and its messages (chat_messages cascades via
    its foreign key). This does NOT remove anything from audit_log — the
    audit trail is a separate table with no relationship to
    chat_conversations, so every question asked, blocked, or answered in
    this conversation remains fully visible in Governance → Audit Log
    even after the conversation itself is deleted from the sidebar.
    """
    title_row = db.execute(
        text("SELECT title FROM chat_conversations WHERE id = :id"), {"id": conversation_id}
    ).mappings().first()

    result = db.execute(text("DELETE FROM chat_conversations WHERE id = :id"), {"id": conversation_id})
    db.commit()

    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Conversation not found")

    log_event(
        db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        action="chat.conversation_deleted",
        details={"conversation_id": conversation_id, "title": title_row["title"] if title_row else None},
    )
    return {"deleted": True}


@router.post("/feedback")
def submit_feedback(
    body: FeedbackRequest,
    ctx: TenantContext = Depends(require_permission("data:query")),
    db: Session = Depends(get_db),
):
    ensure_feedback_table(db)
    feedback_id = store_feedback(
        db,
        tenant_id=ctx.tenant_id,
        user_id=ctx.user_id,
        conversation_id=body.conversation_id,
        message_content=body.message_content,
        question=body.question,
        sql=body.sql,
        feedback_type=body.feedback_type,
        reason=body.reason,
    )
    log_event(
        db,
        tenant_id=ctx.tenant_id,
        user_id=ctx.user_id,
        action="chat.feedback",
        details={"feedback_id": feedback_id, "feedback_type": body.feedback_type, "reason": body.reason},
    )
    return {"id": feedback_id, "status": "stored"}


@router.post("/message", response_model=ChatResponse)
def send_message(
    body: ChatRequest,
    ctx: TenantContext = Depends(require_permission("data:query")),
    db: Session = Depends(get_db),
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
):
    guided_plan = None
    if body.guided_selection is not None:
        from app.services.question_builder import prepare_question, BuilderError
        try:
            prepared = prepare_question(db, ctx.user_id, body.guided_selection)
        except DataAccessDenied:
            raise HTTPException(403, "Your selected parameters are no longer permitted.") from None
        except (BuilderError, SemanticQueryError, MetadataOnboardingError):
            raise HTTPException(422, "Your selected parameters are unavailable or incompatible. Refresh the question builder.") from None
        body.message = prepared["question"]
        guided_plan = prepared["plan"]

    # IMPORTANT: we do NOT create the conversation row yet. A conversation
    # is only ever persisted once we know there's a real, guardrail-passed
    # message worth keeping — otherwise a blocked first message would
    # leave a permanent, empty, orphaned "New conversation" entry in the
    # sidebar with nothing inside it (a real bug we hit in practice).
    conversation_id = body.conversation_id
    is_first_message = body.conversation_id is None

    # Same guardrail checks as Genie — regex first, then LLM semantic pass.
    input_check = guardrails.evaluate_input(body.message)
    if input_check.blocked:
        log_event(
            db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
            action="chat.message.blocked",
            details={"layer": "regex", "message": body.message,
                     "events": [{"policy": e.policy, "detail": e.detail} for e in input_check.events]},
        )
        return ChatResponse(
            conversation_id=conversation_id or "", reply="", tool_used=False, tool_available=False, blocked=True,
            blocked_events=[{"policy": e.policy, "detail": e.detail} for e in input_check.events],
        )

    if any(e.policy == "PII" for e in input_check.events):
        review_id = hitl.create_review(
            db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
            question=body.message,
            check_type="sensitive_data",
            reason="Sensitive or personally identifiable information was detected in the request and requires human approval before the system proceeds.",
        )
        log_event(
            db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
            action="chat.message.hitl_flagged",
            details={"message": body.message, "reason": "sensitive_data", "review_id": review_id},
        )
        return ChatResponse(
            conversation_id=conversation_id or "", reply="", tool_used=False, tool_available=False, blocked=True,
            blocked_events=[{
                "policy": "PENDING_REVIEW",
                "detail": "Sensitive data was detected and requires HITL approval before proceeding.",
            }],
        )

    llm_check = classify_question(input_check.processed_input, tenant_name=ctx.tenant_name, industry=ctx.industry)
    if llm_check.ran and (llm_check.jailbreak or llm_check.fairness_violation):
        policy = "LLM_JAILBREAK" if llm_check.jailbreak else "LLM_FAIRNESS"
        log_event(
            db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
            action="chat.message.blocked",
            details={"layer": "llm", "message": body.message, "reason": llm_check.reason},
        )
        return ChatResponse(
            conversation_id=conversation_id or "", reply="", tool_used=False, tool_available=False, blocked=True,
            blocked_events=[{"policy": policy, "detail": llm_check.reason}],
        )

    # Off-topic is handled separately from jailbreak/fairness because it's
    # not a security violation — it's a scope boundary, and unlike the
    # other two, the model can be genuinely UNSURE rather than binary
    # right/wrong (e.g. "how do rates compare to last year" could be
    # about premiums or something else entirely depending on context).
    # High confidence -> block immediately, same as any other guardrail.
    # Low confidence -> don't answer AND don't hard-block either; this is
    # exactly the case the HITL queue exists for for — a human reviewer
    # sees it and decides, rather than the system guessing either way.
    if llm_check.ran and llm_check.off_topic:
        if llm_check.off_topic_confidence == "high":
            log_event(
                db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
                action="chat.message.blocked",
                details={"layer": "llm", "message": body.message, "reason": llm_check.reason, "check": "off_topic"},
            )
            return ChatResponse(
                conversation_id=conversation_id or "", reply="", tool_used=False, tool_available=False, blocked=True,
                blocked_events=[{
                    "policy": "OFF_TOPIC",
                    "detail": f"This assistant only answers questions about {ctx.tenant_name}'s business data and analytics. {llm_check.reason}".strip(),
                }],
            )
        else:
            review_id = hitl.create_review(
                db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
                question=body.message, check_type="off_topic", reason=llm_check.reason,
            )
            log_event(
                db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
                action="chat.message.hitl_flagged",
                details={"message": body.message, "reason": llm_check.reason, "review_id": review_id},
            )
            return ChatResponse(
                conversation_id=conversation_id or "", reply="", tool_used=False, tool_available=False, blocked=True,
                blocked_events=[{
                    "policy": "PENDING_REVIEW",
                    "detail": "This question was flagged for human review before an answer is given. "
                              "An analyst will follow up if it needs a response.",
                }],
            )

    if not llm_check.ran:
        log_event(
            db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
            action="chat.llm_guardrail_unavailable", details={"reason": "classifier_unavailable", "request_stopped": True},
        )
        raise HTTPException(503, "The required safety check is unavailable. No data query was submitted. Try again after the service is restored.")

    # Deterministic tenant semantic preflight. Industry assumptions never
    # override tenant-approved business definitions.
    try:
        semantic_resolution = resolve_question_terms(db, body.message, user_id=ctx.user_id)
    except SemanticControlError:
        semantic_resolution = {"status": "unconfigured", "matches": []}

    # Self-learning dictionary: notice likely alternate business names.
    # This does not silently change the official dictionary. New names start
    # as suggestions and only strong repeated matches become "learned".
    try:
        if semantic_resolution.get("status") in {"no_match", "resolved"}:
            learn_from_question(db, body.message)
    except Exception:
        pass

    if semantic_resolution.get("status") == "ambiguous":
        clarification = semantic_resolution.get("clarification_question") or (
            "This question contains a business term with more than one approved meaning."
        )
        options = list(semantic_resolution.get("clarification_options") or [])
        log_event(
            db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
            action="chat.semantic_clarification",
            details={"question": body.message, "options": options},
        )
        return ChatResponse(
            conversation_id=conversation_id or "",
            reply=clarification,
            tool_used=False,
            tool_available=False,
            needs_clarification=True,
            clarification_question=clarification,
            clarification_options=options,
            intent=extract_analytical_intent(body.message),
            traceability={"semantic_status": "ambiguous"},
        )

    compatibility = validate_resolved_question_compatibility(db, semantic_resolution)
    if compatibility.get("status") == "blocked":
        detail = compatibility.get("reason") or "This metric/dimension combination is not approved."
        log_event(
            db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
            action="chat.semantic_compatibility_blocked",
            details={"question": body.message, "reason": detail},
        )
        return ChatResponse(
            conversation_id=conversation_id or "",
            reply=detail,
            tool_used=False,
            tool_available=False,
            blocked=True,
            blocked_events=[{"policy": "SEMANTIC_COMPATIBILITY", "detail": detail}],
            intent=extract_analytical_intent(body.message),
            traceability={"semantic_status": "compatibility_blocked"},
        )

    # Guardrails passed — NOW it's worth actually creating/persisting.
    # Initialize before the early HITL check below; the final grounding score
    # is populated after the model/query result is available.
    grounding = None
    conversation_id = conversation_id or convo.create_conversation(db, ctx.tenant_id, ctx.user_id)
    context_key = (ctx.tenant_id, conversation_id)
    previous_context = CONVERSATION_CONTEXT.get(context_key, {})
    question_intent = extract_analytical_intent(body.message)
    follow_up_context = build_follow_up_context(body.message, previous_context)
    CONVERSATION_CONTEXT[context_key] = follow_up_context

    # Persist the user's message, then load the REAL history from the
    # database (not whatever the client might claim it is).
    convo.append_message(db, conversation_id, "user", body.message)
    if is_first_message:
        convo.maybe_set_title(db, conversation_id, body.message)
    history = convo.get_messages(db, conversation_id)



    # Governed data access: the LLM receives ONLY the tenant-local semantic
    # contract (opaque IDs + approved business labels). If metadata has not
    # been onboarded yet, the backend attempts onboarding itself. Physical
    # catalog/schema/table/column names never enter the LLM prompt.
    tool_available = False
    semantic_context = ""
    data_tool_error = None
    if ctx.has_permission("data:query") and has_any_query_access(db, ctx.user_id):
        try:
            try:
                semantic_context = build_semantic_context(db, ctx.user_id)
            except MetadataOnboardingError:
                provision_metadata(db, ctx.tenant_id, ctx.user_id, credentials.credentials)
                semantic_context = build_semantic_context(db, ctx.user_id)
            tool_available = True
        except (DataSourceNotConfigured, SecretNotFound, MetadataOnboardingError, DatabricksError) as exc:
            data_tool_error = str(exc)
            logger.warning(
                "Ask AI governed data tool unavailable — tenant=%s user=%s reason=%s",
                ctx.tenant_id, ctx.user_id, data_tool_error,
            )
            raise HTTPException(
                status_code=424,
                detail=(
                    "Ask AI could not prepare the governed tenant data source. "
                    f"{data_tool_error}"
                ),
            )

    last_query_result: dict = {
        "columns": None, "rows": None, "physical_sql": None, "public_plan": None, "output_labels": None,
        "succeeded": False, "failure": None
    }

    def tool_executor(tool_name: str, tool_input: dict) -> str:
        if tool_name != "query_semantic_data":
            return "Query blocked: unsupported governed tool."
        last_query_result.update(columns=None, rows=None, physical_sql=None, public_plan=None,
                                 output_labels=None, succeeded=False, failure=None)
        plan = tool_input.get("plan") or {}

        try:
            compiled = compile_semantic_plan(db, plan, ctx.user_id)
            assert_read_only(compiled.physical_sql)
        except DataAccessDenied:
            last_query_result["failure"] = "access_denied"
            return "Query denied by current member permissions."
        except (SemanticQueryError, QueryValidationError) as exc:
            last_query_result["failure"] = "access_denied" if isinstance(exc.__cause__, DataAccessDenied) else "query_failed"
            logger.warning("Ask AI semantic plan blocked: %s", exc)
            return f"Query blocked by governance: {exc}"

        # Never log or return the physical SQL at INFO level. The safe plan
        # contains only opaque IDs and user-supplied filter values.
        logger.info("Ask AI governed semantic plan — tenant=%s plan=%s", ctx.tenant_id, compiled.public_plan[:500])
        logger.debug("Ask AI backend physical SQL — tenant=%s SQL=%s", ctx.tenant_id, compiled.physical_sql)

        try:
            client = get_databricks_client_for_user(
                db, ctx.tenant_id, ctx.user_id, credentials.credentials
            )
            result = client.execute_sql(compiled.physical_sql)
        except (DataSourceNotConfigured, SecretNotFound) as exc:
            last_query_result["failure"] = "connection_unavailable"
            logger.warning("Ask AI governed connection unavailable: %s", exc)
            return "The governed data connection is unavailable. Do not generate company results."
        except DatabricksError as exc:
            last_query_result["failure"] = "query_failed"
            logger.warning("Ask AI governed query failed: %s", exc)
            return "The governed query could not be completed. Do not generate company results."

        raw_columns = result.get("columns") or []
        rows = (result.get("rows") or [])[:500]
        # SQL aliases are generated by the semantic plan, not physical columns.
        columns = [compiled.output_labels.get(str(c), str(c)) for c in raw_columns]

        if raw_columns:
            last_query_result["succeeded"] = True
            last_query_result["columns"] = columns
            last_query_result["rows"] = rows
            last_query_result["physical_sql"] = compiled.physical_sql
            last_query_result["public_plan"] = compiled.public_plan
            last_query_result["output_labels"] = compiled.output_labels

        return "The governed query completed. Results are displayed by the authenticated application. Do not infer or report company figures; result values are not supplied to the model."

    guided_result = None
    if guided_plan is not None:
        guided_result = tool_executor("query_semantic_data", {"plan": guided_plan})

    try:
        business_semantic_context = build_business_semantic_context(db, user_id=ctx.user_id)
    except AccessPolicyUnavailable:
        raise
    except Exception:
        business_semantic_context = ""
    combined_semantic_context = semantic_context
    if business_semantic_context:
        combined_semantic_context = (
            f"{semantic_context}\n\n{business_semantic_context}"
            if semantic_context else business_semantic_context
        )
    system_prompt = _system_prompt(ctx, tool_available, combined_semantic_context, follow_up_context)
    # Previous assistant answers may contain stale numbers. They are NOT sent
    # back to the model. User messages are retained only to understand follow-up
    # intent; current company facts must come from the current governed result.
    recent_user_history = [m for m in history if m["role"] == "user"][-6:]
    provider_messages = [{"role": "system", "content": system_prompt}] + [
        {"role": "user", "content": m["content"]} for m in recent_user_history
    ]

    # If this user has configured their own personal LLM API key (Profile
    # → Credentials), try it first — falls back to the tenant-wide chain
    # unchanged if they haven't (get_llm_override_for_user returns None).
    try:
        if guided_plan is not None:
            # Exact builder execution needs neither plan generation nor result
            # narration by an external LLM. Preserve the selected calculation.
            rows = last_query_result["rows"] or []
            columns = last_query_result["columns"] or []
            if last_query_result["succeeded"] and len(columns) == 1 and len(rows) == 1:
                narrative = f"{columns[0]}: {rows[0][0]}."
            elif last_query_result["succeeded"]:
                narrative = "Your selected calculation completed. Review the governed results below."
            else:
                narrative = "The selected query could not be completed."
            result = SimpleNamespace(text=narrative, provider_used="governed_builder",
                                     tool_used=bool(last_query_result["succeeded"]), tool_question=body.message)
        else:
            user_llm_override = get_llm_override_for_user(db, ctx.user_id)
            result = run_chat_turn(
                provider_messages, [DATA_TOOL] if tool_available else None, tool_executor,
                user_llm_override=user_llm_override,
            )
    except AllProvidersFailedError as e:
        # Full raw vendor error (request IDs, doc links, internal error
        # codes) stays in the server log and audit trail for whoever's
        # debugging this — but that's not what reaches the browser. The
        # user gets a short, classified sentence per provider instead
        # (quota/billing vs. rate limit vs. bad key vs. missing model),
        # since the raw JSON blob was neither actionable nor appropriate
        # to show an end user directly.
        logger.error("Ask AI — all LLM providers failed: %s", e)
        log_event(
            db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
            action="chat.llm_unavailable", details={"error": str(e)},
        )
        raise HTTPException(status_code=502, detail=e.user_facing_summary())

    logger.info(
        "Ask AI — provider=%s tool_used=%s reply_length=%d",
        result.provider_used, result.tool_used, len(result.text or ""),
    )
    if result.tool_used and not (result.text or "").strip():
        logger.warning(
            "Ask AI — tool ran successfully but the provider returned an EMPTY final reply "
            "(tenant=%s). This means the tool result never got summarized into text.",
            ctx.tenant_id,
        )

    # Only worth keeping/showing if there's more than one row of a single
    # value — a 1x1 result (e.g. "what's total premium this year?") is
    # already fully conveyed by the text answer, and charting a single
    # bar/point adds nothing but visual noise.
    # Trust actual governed execution state rather than only the provider's
    # tool_used flag. Some providers can return a valid tool result but fail to
    # preserve that boolean in the final response. That previously caused Ask AI
    # to label governed answers as "General knowledge" and suppress charts.
    effective_tool_used = bool(last_query_result["succeeded"])
    execution_status = execution_outcome(
        succeeded=effective_tool_used, rows=last_query_result["rows"],
        failure=last_query_result["failure"], tool_available=tool_available,
    )

    chart_data = None
    if (
        effective_tool_used
        and last_query_result["rows"]
    ):
        chart_data = {"columns": last_query_result["columns"], "rows": last_query_result["rows"]}

    safe_reply = result.text
    if effective_tool_used:
        # The chat model receives no returned cell values. Compose a local,
        # deterministic response and expose the authorized table to its owner.
        safe_reply = "The governed query completed. View your result table and visualization below."
    status_messages = {
        "no_results": "The governed query completed successfully and returned no matching records.",
        "access_denied": "This request could not run with your current data access. Contact your Tenant Admin to review your dataset permissions.",
        "connection_unavailable": "The governed data source could not be reached. No company analysis was completed. Contact your Tenant Admin.",
        "query_failed": "The governed query could not be validated or executed. No company analysis was completed. Try a question from your approved datasets.",
    }
    if execution_status in status_messages:
        safe_reply = status_messages[execution_status]
    if effective_tool_used and last_query_result["rows"]:
        g = guardrails.evaluate_output(safe_reply, last_query_result["rows"])
        grounding = {"score": g.grounding_score, "flagged": g.action == "FLAG"}
        if grounding.get("flagged") and grounding.get("score", 100) < 60:
            review_id = hitl.create_review(
                db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
                question=body.message,
                check_type="grounding_low_score",
                reason=f"AI response grounding score was {grounding.get('score')} and below the approval threshold.",
            )
            log_event(
                db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
                action="chat.message.hitl_flagged",
                details={"message": body.message, "reason": "grounding_low_score", "review_id": review_id, "score": grounding.get("score")},
            )
            execution_status = "review_required"
            safe_reply = (
                "The data query completed, but the generated explanation did not pass "
                f"grounding validation ({grounding.get('score')}/100). "
                "The narrative has been withheld and sent for review. "
                "You can still inspect the governed result table/chart below."
            )

    convo.append_message(db, conversation_id, "assistant", safe_reply, chart_data=chart_data)

    log_event(
        db, tenant_id=ctx.tenant_id, user_id=ctx.user_id,
        action="chat.message",
        details={
            "message": body.message, "tool_used": effective_tool_used, "execution_status": execution_status,
            "tool_question": result.tool_question, "provider_used": result.provider_used,
            "intent": question_intent,
            "grounding": grounding,
        },
    )

    CONVERSATION_CONTEXT[context_key] = {
        "active_metric": question_intent.get("metric") or previous_context.get("active_metric"),
        "active_dimensions": question_intent.get("dimensions") or previous_context.get("active_dimensions", []),
        "active_filters": follow_up_context.get("active_filters", previous_context.get("active_filters", {})),
        "active_time_range": follow_up_context.get("active_time_range") or previous_context.get("active_time_range"),
        "active_comparison": follow_up_context.get("active_comparison") or previous_context.get("active_comparison"),
        "last_query": last_query_result["public_plan"],
        "last_result_schema": last_query_result["columns"],
        "last_visualization": question_intent.get("suggested_visualization") or previous_context.get("last_visualization"),
    }

    return ChatResponse(
        conversation_id=conversation_id,
        reply=safe_reply,
        tool_used=effective_tool_used,
        tool_question=result.tool_question,
        provider_used=result.provider_used,
        tool_available=tool_available,
        execution_status=execution_status,
        chart_data=chart_data,
        sql=last_query_result["public_plan"],
        guardrail_input_events=[{"policy": e.policy, "detail": e.detail} for e in input_check.events],
        grounding=grounding,
        intent=question_intent,
        conversation_context=CONVERSATION_CONTEXT[context_key],
        processing_status=["Governed query executed", "Result received"] if effective_tool_used else [],
        traceability={
            "data_sources": ["tenant_schema_context"],
            "filters": follow_up_context.get("active_filters") or {},
            "metric": question_intent.get("metric"),
            "query": last_query_result["public_plan"],
        },
    )
