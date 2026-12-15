"""Describe identity selection without decrypting credentials or testing a source."""
from sqlalchemy import text
from app.services.connection_policy import policy_connections
from app.services.credential_session_cache import get_session_credentials


def connection_context(db, user_id, session_token):
    connections = policy_connections(db)
    config = connections[0].get("config") if len(connections) == 1 else None
    config = config if isinstance(config, dict) else {}
    allowed = config.get("allow_personal_databricks") is True
    method = config.get("auth_method", "pat")
    authentication_ready = bool((method == "pat" and connections and connections[0].get("secret_ref")) or
                                (method == "oauth_m2m" and connections and connections[0].get("secret_ref") and config.get("client_id")) or
                                (method == "workload_identity" and config.get("federation_profile_id")))
    company_configured = bool(len(connections) == 1 and config.get("host") and config.get("warehouse_id")
                              and authentication_ready)
    mode = "company" if company_configured else "company_incomplete" if len(connections) == 1 else "selection_required" if connections else "unconfigured"
    if allowed:
        session = get_session_credentials(session_token) or {}
        # Match the client resolver's precedence: opted-in session first,
        # then complete persisted personal configuration, then company.
        if session.get("databricks_host") and session.get("databricks_pat"):
            mode = "personal_session" if session.get("databricks_warehouse_id") else "personal_incomplete"
        else:
            row = db.execute(text("""SELECT databricks_host, databricks_warehouse_id, databricks_pat_secret_ref
                                     FROM user_credentials WHERE user_id=:uid"""), {"uid": user_id}).mappings().first()
            if row and row["databricks_host"] and row["databricks_warehouse_id"] and row["databricks_pat_secret_ref"]:
                mode = "personal_saved"
    messages = {
        "company": "Analytix AI uses your company's Databricks connection.",
        "company_incomplete": "Your company's Databricks connection needs setup by your Tenant Admin.",
        "personal_session": "Analytix AI uses your personal Databricks connection for this session.",
        "personal_saved": "Analytix AI uses your saved personal Databricks connection.",
        "personal_incomplete": "Your session's personal Databricks connection is incomplete.",
        "selection_required": "Multiple company connections are configured. Ask your Tenant Admin to review source selection.",
        "unconfigured": "No company Databricks connection is configured. Contact your Tenant Admin.",
    }
    return {"mode": mode, "message": messages[mode], "personal_allowed": allowed,
            "company_configured": company_configured, "live_verified": False,
            "genie_message": "Genie uses its separately approved company connection and Space permissions."}
