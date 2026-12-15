"""
Real authentication: email/password + generic OAuth (Microsoft, Google,
GitHub, Facebook). Sits alongside auth/fake_auth.py's demo login during
local development — both issue the exact same token shape via
auth/tokens.py, so nothing downstream needs to know which one ran.
"""
import secrets
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import RedirectResponse
from jose import jwt, JWTError
from pydantic import BaseModel, EmailStr, field_validator
from sqlalchemy.orm import Session
from sqlalchemy import text

from app import config
from app.database import get_db, set_tenant_context, tenant_session
from app.auth.password import hash_password, verify_password
from app.auth.tokens import issue_access_token, issue_platform_admin_token
from app.auth.oauth_providers import get_provider, all_providers, extract_identity

router = APIRouter(prefix="/auth", tags=["auth"])

STATE_ALGO = "HS256"


def _make_state() -> str:
    payload = {"nonce": secrets.token_urlsafe(16), "exp": datetime.now(timezone.utc) + timedelta(minutes=10)}
    return jwt.encode(payload, config.OAUTH_STATE_SECRET, algorithm=STATE_ALGO)


def _verify_state(state: str) -> None:
    try:
        jwt.decode(state, config.OAUTH_STATE_SECRET, algorithms=[STATE_ALGO])
    except JWTError:
        raise HTTPException(status_code=400, detail="Invalid or expired sign-in attempt — please try again.")


@router.get("/providers")
def list_providers():
    """Which OAuth providers are actually usable right now — the
    frontend only renders a button for ones that return true here."""
    return {p.name: p.is_configured() for p in all_providers()}


class SignupRequest(BaseModel):
    email: EmailStr
    password: str
    display_name: str
    company_name: str
    industry: str = "unspecified"

    @field_validator("display_name", "company_name")
    @classmethod
    def validate_names(cls, value: str, info):
        value = value.strip()
        if len(value) < 2:
            raise ValueError(f"{info.field_name.replace('_', ' ').title()} must be at least 2 characters")
        limit = 100 if info.field_name == "display_name" else 120
        if len(value) > limit:
            raise ValueError(f"{info.field_name.replace('_', ' ').title()} is too long")
        return value

    @field_validator("password")
    @classmethod
    def validate_signup_password(cls, value: str):
        if len(value) < 8:
            raise ValueError("Password must be at least 8 characters")
        if len(value) > 128:
            raise ValueError("Password must be 128 characters or fewer")
        return value


@router.post("/signup")
def signup(body: SignupRequest, db: Session = Depends(get_db)):
    if len(body.password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters.")

    existing = db.execute(
        text("SELECT 1 FROM user_directory WHERE lower(email) = lower(:email)"),
        {"email": body.email},
    ).first()
    if existing:
        raise HTTPException(status_code=409, detail="An account with that email already exists.")

    tenant_row = db.execute(
        text("SELECT id FROM tenants WHERE lower(name) = lower(:name) AND is_active = true"),
        {"name": body.company_name, "industry": body.industry},
    ).mappings().first()
    if not tenant_row:
        raise HTTPException(
            status_code=400,
            detail="This company is not provisioned yet. Create its tenant database first.",
        )
    tenant_id = str(tenant_row["id"])
    try:
        with tenant_session(tenant_id) as tenant_db:
            user_row = tenant_db.execute(
                text(
                    "INSERT INTO users (email, display_name, password_hash, auth_provider) "
                    "VALUES (:email, :display_name, :password_hash, 'local') RETURNING id"
                ),
                {"email": body.email, "display_name": body.display_name,
                 "password_hash": hash_password(body.password)},
            ).mappings().first()
            user_id = str(user_row["id"])
            role_row = tenant_db.execute(text("SELECT id FROM roles ORDER BY created_at ASC LIMIT 1")).mappings().first()
            if role_row:
                tenant_db.execute(
                    text("INSERT INTO user_roles (user_id, role_id) VALUES (:user_id, :role_id)"),
                    {"user_id": user_id, "role_id": role_row["id"]},
                )
            tenant_db.commit()
    except Exception as exc:
        if "unique" in str(exc).lower() or "duplicate" in str(exc).lower():
            raise HTTPException(status_code=409, detail="An account with that email already exists.")
        raise

    db.execute(
        text("INSERT INTO user_directory (email, tenant_id, user_id) VALUES (:email, :tenant_id, :user_id)"),
        {"email": body.email, "tenant_id": tenant_id, "user_id": user_id},
    )
    db.commit()

    token = issue_access_token(user_id=user_id, tenant_id=tenant_id)
    return {"access_token": token}


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


@router.post("/login")
def login(body: LoginRequest, db: Session = Depends(get_db)):
    platform_admin = db.execute(
        text(
            "SELECT id, password_hash, is_active, locked_until "
            "FROM platform_admins WHERE lower(email) = lower(:email)"
        ),
        {"email": body.email},
    ).mappings().first()
    if platform_admin:
        if not platform_admin["is_active"]:
            raise HTTPException(status_code=401, detail="Incorrect email or password.")
        if platform_admin["locked_until"] and platform_admin["locked_until"] > datetime.now(timezone.utc):
            raise HTTPException(status_code=423, detail="Too many failed attempts. Try again in a few minutes.")
        if not verify_password(body.password, platform_admin["password_hash"]):
            db.execute(
                text(
                    "UPDATE platform_admins SET failed_login_attempts = failed_login_attempts + 1, "
                    "locked_until = CASE WHEN failed_login_attempts + 1 >= :threshold "
                    "THEN now() + (:lock_minutes * interval '1 minute') ELSE locked_until END "
                    "WHERE id = :id"
                ),
                {"id": platform_admin["id"], "threshold": config.ACCOUNT_LOCK_THRESHOLD,
                 "lock_minutes": config.ACCOUNT_LOCK_MINUTES},
            )
            db.commit()
            raise HTTPException(status_code=401, detail="Incorrect email or password.")
        db.execute(
            text(
                "UPDATE platform_admins SET failed_login_attempts = 0, locked_until = NULL, "
                "last_login_at = now() WHERE id = :id"
            ),
            {"id": platform_admin["id"]},
        )
        db.commit()
        return {"access_token": issue_platform_admin_token(str(platform_admin["id"]))}

    directory_row = db.execute(
        text("SELECT tenant_id, user_id FROM user_directory WHERE lower(email) = lower(:email)"),
        {"email": body.email},
    ).mappings().first()
    if not directory_row:
        # Same error either way — don't reveal whether the email exists.
        raise HTTPException(status_code=401, detail="Incorrect email or password.")

    tenant_id = str(directory_row["tenant_id"])
    user_id = str(directory_row["user_id"])
    try:
        with tenant_session(tenant_id) as tenant_db:
            row = tenant_db.execute(
                text("SELECT * FROM users WHERE id = :user_id AND lower(email) = lower(:email)"),
                {"user_id": user_id, "email": body.email},
            ).mappings().first()
            if not row:
                raise HTTPException(status_code=401, detail="Incorrect email or password.")

            if row["locked_until"] and row["locked_until"] > datetime.now(timezone.utc):
                raise HTTPException(status_code=423, detail="Too many failed attempts. Try again in a few minutes.")

            if row["auth_provider"] != "local":
                raise HTTPException(
                    status_code=400,
                    detail=f"This account signs in with {row['auth_provider'].title()} — use that option instead.",
                )

            if not verify_password(body.password, row["password_hash"]):
                tenant_db.execute(
                    text(
                        "UPDATE users SET failed_login_attempts = failed_login_attempts + 1, "
                        "locked_until = CASE WHEN failed_login_attempts + 1 >= :threshold "
                        "THEN now() + (:lock_minutes * interval '1 minute') ELSE locked_until END "
                        "WHERE id = :id"
                    ),
                    {"id": row["id"], "threshold": config.ACCOUNT_LOCK_THRESHOLD,
                     "lock_minutes": config.ACCOUNT_LOCK_MINUTES},
                )
                tenant_db.commit()
                raise HTTPException(status_code=401, detail="Incorrect email or password.")

            tenant_db.execute(
                text("UPDATE users SET failed_login_attempts = 0, locked_until = NULL, last_login_at = now() WHERE id = :id"),
                {"id": row["id"]},
            )
            tenant_db.commit()
    except LookupError:
        raise HTTPException(status_code=401, detail="Incorrect email or password.")

    token = issue_access_token(user_id=user_id, tenant_id=tenant_id)
    return {"access_token": token}


@router.get("/oauth/{provider_name}/start")
def oauth_start(provider_name: str):
    provider = get_provider(provider_name)
    if not provider or not provider.is_configured():
        raise HTTPException(status_code=501, detail=f"{provider_name.title()} sign-in isn't configured on this server yet.")

    redirect_uri = f"{config.BACKEND_BASE_URL}/auth/oauth/{provider_name}/callback"
    params = {
        "client_id": provider.client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": provider.scope,
        "state": _make_state(),
    }
    query = str(httpx.QueryParams(params))
    return RedirectResponse(f"{provider.authorize_url}?{query}")


@router.get("/oauth/{provider_name}/callback")
def oauth_callback(
    provider_name: str,
    code: str = Query(...),
    state: str = Query(...),
    db: Session = Depends(get_db),
):
    _verify_state(state)
    provider = get_provider(provider_name)
    if not provider or not provider.is_configured():
        raise HTTPException(status_code=501, detail=f"{provider_name.title()} sign-in isn't configured on this server.")

    redirect_uri = f"{config.BACKEND_BASE_URL}/auth/oauth/{provider_name}/callback"

    token_resp = httpx.post(
        provider.token_url,
        data={
            "client_id": provider.client_id,
            "client_secret": provider.client_secret,
            "code": code,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        },
        headers={"Accept": "application/json"},
        timeout=15,
    )
    if token_resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"{provider.display_name} token exchange failed.")
    access_token = token_resp.json().get("access_token")
    if not access_token:
        raise HTTPException(status_code=502, detail=f"{provider.display_name} did not return an access token.")

    userinfo_resp = httpx.get(provider.userinfo_url, headers={"Authorization": f"Bearer {access_token}"}, timeout=15)
    userinfo = userinfo_resp.json() if userinfo_resp.status_code == 200 else {}

    fallback_emails = None
    if provider.email_fallback_url and not userinfo.get("email"):
        fb_resp = httpx.get(provider.email_fallback_url, headers={"Authorization": f"Bearer {access_token}"}, timeout=15)
        if fb_resp.status_code == 200:
            fallback_emails = fb_resp.json()

    subject, email, display_name = extract_identity(provider_name, userinfo, fallback_emails)
    if not subject:
        raise HTTPException(status_code=502, detail=f"{provider.display_name} didn't return an identity we could use.")

    if not email:
        raise HTTPException(status_code=400, detail="This provider did not return an email address.")

    directory_row = db.execute(
        text("SELECT tenant_id, user_id FROM user_directory WHERE lower(email) = lower(:email)"),
        {"email": email},
    ).mappings().first()
    if not directory_row:
        raise HTTPException(
            status_code=403,
            detail="Your account is not provisioned. Ask an administrator to add you to a tenant.",
        )

    tenant_id = str(directory_row["tenant_id"])
    user_id = str(directory_row["user_id"])
    with tenant_session(tenant_id) as tenant_db:
        user = tenant_db.execute(
            text("SELECT id, is_active, oauth_subject FROM users WHERE id = :id"),
            {"id": user_id},
        ).mappings().first()
        if not user or not user["is_active"]:
            raise HTTPException(status_code=401, detail="User account is inactive.")
        if user["oauth_subject"] and user["oauth_subject"] != subject:
            raise HTTPException(status_code=409, detail="This email is linked to a different OAuth identity.")
        tenant_db.execute(
            text(
                "UPDATE users SET auth_provider = :provider, oauth_subject = :subject, "
                "last_login_at = now(), failed_login_attempts = 0, locked_until = NULL WHERE id = :id"
            ),
            {"provider": provider_name, "subject": subject, "id": user_id},
        )
        tenant_db.commit()

    token = issue_access_token(user_id=user_id, tenant_id=tenant_id)
    return RedirectResponse(f"{config.FRONTEND_BASE_URL}/?token={token}")
