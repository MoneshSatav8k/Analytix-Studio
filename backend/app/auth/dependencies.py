"""
This is the ONE place that decides "who is making this request." Every
protected endpoint depends on get_current_user() below — it never trusts
anything else the request might claim about identity.

Today, verify_token() calls the fake auth module. Later, when real Entra ID
is wired in, only verify_token() changes (to validate a real Microsoft-
signed token instead) — every endpoint using get_current_user() is
untouched.
"""
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from jose import JWTError
from sqlalchemy.orm import Session

from app.database import get_db, set_tenant_context
from app.auth.fake_auth import decode_fake_token
from app.services.tenant_resolver import TenantContext, resolve_platform_admin_context, resolve_tenant_context

# HTTPBearer makes the /docs page's "Authorize" button simply ask for the
# token value itself (the string you got back from POST /auth/login) —
# rather than a username/password form, which doesn't match how our login
# actually works. This will be swapped for real Entra ID token validation
# later, but the /docs "Authorize" experience stays the same either way.
bearer_scheme = HTTPBearer(auto_error=False)


def verify_token(token: str) -> dict:
    """
    TODO (Phase 1, once Entra ID App Registration exists): replace this
    call with real validation against Entra ID's public keys (JWKS).
    Everything calling this function does not need to change.
    """
    try:
        return decode_fake_token(token)
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
        )


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> TenantContext:
    """
    Validates the token, then resolves the full tenant/user/role/permission
    context from the database. Also sets the Postgres session variable that
    activates Row-Level Security for this request.
    """
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Sign in and send a Bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    claims = verify_token(credentials.credentials)
    user_id = claims.get("sub")
    tenant_id = claims.get("tenant_id")

    if not user_id or not tenant_id:
        raise HTTPException(status_code=401, detail="Token missing required claims")

    if claims.get("principal_type") == "platform_admin":
        context = resolve_platform_admin_context(db, user_id)
        if context is None:
            raise HTTPException(status_code=401, detail="Platform administrator not found")
        return context

    # Activate Row-Level Security for this database session BEFORE
    # querying anything else, so even a coding mistake below cannot
    # accidentally return another tenant's rows. user_id is included
    # here (not just tenant_id) because user_credentials' RLS policy
    # checks BOTH tenant_id and user_id — leaving user_id unset made
    # every personal-credential lookup outside of credentials.py's own
    # routes (which were separately re-setting it themselves) silently
    # return zero rows, even for a real, correctly-saved row, which is
    # what made Ask AI / Genie / Use Cases wrongly fall back to the
    # tenant-wide shared connection instead of the user's own.
    set_tenant_context(db, tenant_id, user_id)

    context = resolve_tenant_context(db, user_id=user_id, tenant_id=tenant_id)
    if context is None:
        raise HTTPException(status_code=401, detail="User or tenant not found")

    return context
