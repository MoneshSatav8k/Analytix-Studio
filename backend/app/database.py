"""Platform/tenant database routing and request-scoped sessions."""
from functools import lru_cache
from contextlib import contextmanager

from fastapi import Request
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from app import config
from app.auth.tokens import decode_access_token

platform_engine = create_engine(config.PLATFORM_DATABASE_URL, pool_pre_ping=True)


@lru_cache(maxsize=256)
def get_tenant_engine(db_name: str):
    """Create/reuse an engine for a trusted database name from the platform DB."""
    url = URL.create(
        "postgresql+psycopg2",
        username=config.TENANT_DATABASE_USER,
        password=config.TENANT_DATABASE_PASSWORD,
        host=config.TENANT_DATABASE_HOST,
        port=config.TENANT_DATABASE_PORT,
        database=db_name,
        query={"sslmode": config.TENANT_DATABASE_SSLMODE},
    )
    return create_engine(url, pool_pre_ping=True)


def _tenant_database_name(tenant_id: str) -> str | None:
    """Resolve a tenant database using the platform database phone book."""
    with platform_engine.connect() as connection:
        row = connection.execute(
            text("SELECT db_name FROM tenants WHERE id = :tenant_id AND is_active = true"),
            {"tenant_id": tenant_id},
        ).mappings().first()
    return row["db_name"] if row else None


def get_platform_tenant(tenant_id: str) -> dict | None:
    """Return routing metadata for a tenant from the platform database."""
    with platform_engine.connect() as connection:
        row = connection.execute(
            text("SELECT id, name, industry, is_active, db_name FROM tenants WHERE id = :tenant_id"),
            {"tenant_id": tenant_id},
        ).mappings().first()
    return dict(row) if row else None


@contextmanager
def tenant_session(tenant_id: str):
    """Open a short-lived session against one resolved tenant database."""
    tenant = get_platform_tenant(tenant_id)
    if not tenant or not tenant["is_active"]:
        raise LookupError("Tenant is missing or inactive")
    connection = get_tenant_engine(tenant["db_name"]).connect()
    session = Session(bind=connection)
    try:
        yield session
    finally:
        session.rollback()
        session.close()
        connection.close()


def _tenant_id_from_request(request: Request) -> str | None:
    authorization = request.headers.get("Authorization", "")
    if not authorization.lower().startswith("bearer "):
        return None
    try:
        return decode_access_token(authorization[7:].strip()).get("tenant_id")
    except Exception:
        return None


def _is_platform_admin_request(request: Request) -> bool:
    authorization = request.headers.get("Authorization", "")
    if not authorization.lower().startswith("bearer "):
        return False
    try:
        return decode_access_token(authorization[7:].strip()).get("principal_type") == "platform_admin"
    except Exception:
        return False


def get_db(request: Request):
    """
    FastAPI dependency — gives each request its own database session.

    IMPORTANT: this binds the Session to ONE specific, explicitly-checked-
    out Connection for the entire request, rather than binding it to the
    Engine directly. This matters because of a real bug we hit: when a
    Session is bound to the Engine, every db.commit() releases its
    connection back to the pool, and the NEXT query checks out a
    connection again — which, under real concurrent traffic (multiple
    simultaneous requests competing for the pool), is not guaranteed to
    be the same physical connection. Since our tenant context (see
    set_tenant_context below) is set via a Postgres session-level
    variable on ONE physical connection, a request that silently starts
    using a different connection mid-request would lose that context —
    exactly what we observed happening intermittently. Holding one
    Connection for the whole request, and only releasing it back to the
    pool when the request ends, makes this impossible: every query in a
    request always runs on the same physical connection, no matter how
    many times we commit.
    """
    tenant_id = _tenant_id_from_request(request)
    if tenant_id and not _is_platform_admin_request(request):
        db_name = _tenant_database_name(tenant_id)
        if not db_name:
            raise RuntimeError("Active tenant database was not found in the platform database")
        engine = get_tenant_engine(db_name)
        request.state.tenant_database_name = db_name
    else:
        engine = platform_engine

    connection = engine.connect()
    db = Session(bind=connection)
    try:
        yield db
    finally:
        try:
            db.rollback()
            connection.execute(text("RESET app.current_user_id"))
            connection.commit()
        except Exception:
            # Connection may already be in a bad state (e.g. the request
            # itself failed with a database error) — don't let cleanup
            # itself raise and mask the original error.
            db.rollback()
        db.close()
        connection.close()


def set_tenant_context(db: Session, tenant_id: str, user_id: str | None = None) -> None:
    """
    Tells Postgres "for the rest of this database session, only show rows
    belonging to this tenant." This is what makes the Row-Level Security
    policies in schema.sql actually take effect — it is a SECOND layer of
    protection underneath our own application-code checks, so a bug in
    Python code alone cannot leak one tenant's rows to another.

    Also optionally sets app.current_user_id — needed for the ONE table
    (user_credentials) whose RLS policy is scoped to a specific user, not
    just their tenant. Every other table only checks tenant_id; this is
    intentionally stricter, since credentials are personal, not shared
    within the company.
    """
    # Separate tenant databases do not need tenant_id RLS. Setting this
    # variable remains harmless and supports older databases during migration.
    db.execute(text("SET app.current_tenant_id = :tenant_id"), {"tenant_id": tenant_id})
    if user_id:
        db.execute(text("SET app.current_user_id = :user_id"), {"user_id": user_id})


def set_tenant_schema(db: Session, schema_name: str) -> None:
    """Legacy no-op retained for callers while databases are migrated."""
    return None
