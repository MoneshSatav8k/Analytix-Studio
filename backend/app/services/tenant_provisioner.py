"""Provision and remove a physical PostgreSQL database for a tenant.

Tenant databases are deliberately separate from the platform database.  This
module owns the lifecycle boundary so callers do not need to build raw CREATE
or DROP DATABASE statements themselves.
"""
from pathlib import Path
import re

import psycopg2
from psycopg2 import sql
from sqlalchemy.engine import make_url
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import config
from app.services.role_catalog import seed_domain_roles

ROOT = Path(__file__).resolve().parents[3]
TEMPLATE_SQL = ROOT / "database" / "02_tenant_database_template.sql"
GRANT_SQL = ROOT / "database" / "01b_grant_app_access_per_database.sql"
SEMANTIC_METADATA_SQL = ROOT / "database" / "add_semantic_metadata_registry.sql"
SEMANTIC_CONTROL_SQL = ROOT / "database" / "add_semantic_control_plane.sql"
SEMANTIC_LEARNING_SQL = ROOT / "database" / "add_auto_semantic_learning.sql"
SEMANTIC_KPI_SQL = ROOT / "database" / "add_semantic_kpi_suggestions.sql"
DATA_ACCESS_SQL = ROOT / "database" / "add_role_data_access.sql"
_MANAGED_DB_RE = re.compile(r"^tenant_[a-z0-9_]+$")


def _safe_db_name(name: str, tenant_id: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:40] or "tenant"
    return f"tenant_{slug}_{tenant_id.replace('-', '')[:8]}"


def _maintenance_url():
    raw = config.PROVISIONER_DATABASE_URL or config.PLATFORM_DATABASE_URL
    url = make_url(raw)
    return url.set(database=url.database or "postgres")


def _connect(db_name: str):
    url = _maintenance_url()
    return psycopg2.connect(
        host=url.host,
        port=url.port or 5432,
        user=url.username,
        password=url.password,
        dbname=db_name,
        sslmode=url.query.get("sslmode", "prefer"),
    )


def _run_sql(db_name: str, sql_path: Path) -> None:
    script = sql_path.read_text(encoding="utf-8")
    conn = _connect(db_name)
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(script)
    finally:
        conn.close()




def _seed_domain_role_catalog(db_name: str, industry: str) -> None:
    """Seed protected Tenant Admin + industry business roles and persist them."""
    url = _maintenance_url().set(database=db_name)
    engine = create_engine(url, pool_pre_ping=True)
    try:
        # Session owns the transaction from the first statement.  Do not bind
        # it to a Connection with a pre-existing outer transaction.
        with Session(engine) as session:
            seed_domain_roles(
                session,
                industry,
                migrate_legacy_team_member=False,
            )
            # seed_domain_roles commits; this keeps the lifecycle explicit.
            session.commit()
    finally:
        engine.dispose()


def _validate_managed_db_name(db_name: str) -> None:
    """Refuse to ever drop a non-tenant database by mistake."""
    if not _MANAGED_DB_RE.fullmatch(db_name or ""):
        raise ValueError("Refusing to manage an unsafe tenant database name")

    maintenance_db = _maintenance_url().database or "postgres"
    if db_name == maintenance_db:
        raise ValueError("Refusing to drop the maintenance/platform database")


def tenant_database_exists(db_name: str) -> bool:
    _validate_managed_db_name(db_name)
    url = _maintenance_url()
    conn = _connect(url.database or "postgres")
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db_name,))
            return cur.fetchone() is not None
    finally:
        conn.close()


def deprovision_tenant_database(db_name: str) -> bool:
    """Drop one managed tenant database, including active connections.

    Returns True when a database was actually present and removed, False when
    it had already gone.  Any permission/connection error is intentionally
    raised so the caller does not delete the platform tenant row and leave an
    untracked database behind.
    """
    _validate_managed_db_name(db_name)
    url = _maintenance_url()
    conn = _connect(url.database or "postgres")
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db_name,))
            if cur.fetchone() is None:
                return False
            # Identifier quoting is handled by psycopg2.sql.Identifier; the
            # database name is never interpolated as raw SQL.
            cur.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(db_name)))
            return True
    finally:
        conn.close()


def provision_tenant_database(name: str, tenant_id: str, industry: str = "other") -> str:
    db_name = _safe_db_name(name, tenant_id)
    _validate_managed_db_name(db_name)
    url = _maintenance_url()
    conn = _connect(url.database or "postgres")
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db_name,))
            if cur.fetchone() is None:
                cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name)))
    finally:
        conn.close()

    try:
        _run_sql(db_name, TEMPLATE_SQL)

        # Install tenant-local analytics control-plane objects in dependency
        # order.  The Data Access schema references Semantic metrics and
        # dimensions, so Semantic must be installed first.
        _run_sql(db_name, SEMANTIC_METADATA_SQL)
        _run_sql(db_name, SEMANTIC_CONTROL_SQL)
        _run_sql(db_name, SEMANTIC_LEARNING_SQL)
        _run_sql(db_name, SEMANTIC_KPI_SQL)
        _run_sql(db_name, DATA_ACCESS_SQL)

        _seed_domain_role_catalog(db_name, industry)

        # Run grants last so the restricted runtime account can use every
        # object created during provisioning without becoming an owner.
        _run_sql(db_name, GRANT_SQL)
    except Exception:
        # Failed initialisation must not leave a half-built tenant database.
        # Do not hide cleanup failures; callers need to know if manual cleanup
        # is required.
        deprovision_tenant_database(db_name)
        raise
    return db_name
