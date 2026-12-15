"""Install/repair the tenant-local Semantic Layer and Data Access control plane.

Run from the backend directory:
    python scripts/migrate_tenant_control_plane.py

This script is intentionally separate from the domain-RBAC migration.
It runs only against active physical TENANT databases and uses the privileged
provisioner/platform PostgreSQL account for schema changes.

It installs, in dependency order:
  1. tenant metadata registry
  2. semantic control plane
  3. semantic onboarding/self-learning tables
  4. semantic KPI suggestion table
  5. role/user data-access control tables

It then repairs runtime privileges for TENANT_DATABASE_USER and verifies the
objects through a fresh database connection before printing OK.
"""
from __future__ import annotations

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import psycopg2
from psycopg2 import sql as pg_sql
from sqlalchemy import text
from sqlalchemy.engine import make_url

from app import config
from app.database import platform_engine


ROOT = Path(__file__).resolve().parents[2]
DATABASE_DIR = ROOT / "database"

MIGRATIONS = (
    DATABASE_DIR / "add_semantic_metadata_registry.sql",
    DATABASE_DIR / "add_semantic_control_plane.sql",
    DATABASE_DIR / "add_auto_semantic_learning.sql",
    DATABASE_DIR / "add_semantic_kpi_suggestions.sql",
    DATABASE_DIR / "add_role_data_access.sql",
)

SEMANTIC_TABLES = (
    "semantic_profiles",
    "semantic_concepts",
    "semantic_terms",
    "semantic_metrics",
    "semantic_dimensions",
    "semantic_bindings",
    "semantic_relationships",
    "semantic_compatibility",
    "tenant_semantic_overrides",
    "semantic_versions",
    "verified_queries",
    "semantic_onboarding_suggestions",
    "semantic_term_learning",
    "semantic_kpi_suggestions",
)

DATA_ACCESS_TABLES = (
    "data_access_settings",
    "role_data_access",
    "user_data_access_overrides",
)

BASE_REQUIRED_TABLES = (
    "users",
    "roles",
    "permissions",
    "role_permissions",
    "user_roles",
)

METADATA_TABLES = (
    "metadata_sources",
    "metadata_tables",
    "metadata_columns",
    "metadata_relationships",
)


def _admin_url(db_name: str):
    raw = config.PROVISIONER_DATABASE_URL or config.PLATFORM_DATABASE_URL
    if not raw:
        raise RuntimeError(
            "PROVISIONER_DATABASE_URL or PLATFORM_DATABASE_URL must be configured"
        )
    return make_url(raw).set(database=db_name)


def _connect(db_name: str):
    url = _admin_url(db_name)
    return psycopg2.connect(
        host=url.host,
        port=url.port or 5432,
        user=url.username,
        password=url.password,
        dbname=db_name,
        sslmode=url.query.get("sslmode", "prefer"),
    )


def _table_names(cur) -> set[str]:
    cur.execute(
        """
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema='public'
        """
    )
    return {str(row[0]) for row in cur.fetchall()}


def _preflight(db_name: str) -> None:
    conn = _connect(db_name)
    try:
        with conn.cursor() as cur:
            present = _table_names(cur)
        missing = sorted(set(BASE_REQUIRED_TABLES) - present)
        if missing:
            raise RuntimeError(
                "Tenant base schema is incomplete; missing: " + ", ".join(missing)
            )
    finally:
        conn.close()


def _run_sql_file(db_name: str, path: Path) -> None:
    if not path.exists():
        raise FileNotFoundError(
            f"Required migration file not found: {path}. "
            "Restore the database SQL files before running this migration."
        )
    script = path.read_text(encoding="utf-8")
    conn = _connect(db_name)
    try:
        # The project SQL files are idempotent and contain their own BEGIN/COMMIT.
        with conn.cursor() as cur:
            cur.execute(script)
        # Commit any trailing transaction state not already committed by script.
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _grant_runtime_access(db_name: str) -> None:
    runtime_user = config.TENANT_DATABASE_USER
    if not runtime_user:
        raise RuntimeError("TENANT_DATABASE_USER is not configured")

    all_tables = (
        *METADATA_TABLES,
        *SEMANTIC_TABLES,
        *DATA_ACCESS_TABLES,
    )

    conn = _connect(db_name)
    try:
        with conn.cursor() as cur:
            cur.execute(
                pg_sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(
                    pg_sql.Identifier(runtime_user)
                )
            )

            cur.execute(
                pg_sql.SQL(
                    "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE {} TO {}"
                ).format(
                    pg_sql.SQL(", ").join(
                        pg_sql.Identifier("public", name) for name in all_tables
                    ),
                    pg_sql.Identifier(runtime_user),
                )
            )

            cur.execute(
                pg_sql.SQL(
                    "GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES "
                    "IN SCHEMA public TO {}"
                ).format(pg_sql.Identifier(runtime_user))
            )

            # Objects created later by the same provisioner/migration role
            # automatically remain accessible to the restricted app role.
            cur.execute(
                pg_sql.SQL(
                    "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
                    "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {}"
                ).format(pg_sql.Identifier(runtime_user))
            )
            cur.execute(
                pg_sql.SQL(
                    "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
                    "GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO {}"
                ).format(pg_sql.Identifier(runtime_user))
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _verify(db_name: str) -> dict:
    runtime_user = config.TENANT_DATABASE_USER
    required = set(METADATA_TABLES + SEMANTIC_TABLES + DATA_ACCESS_TABLES)

    conn = _connect(db_name)
    try:
        with conn.cursor() as cur:
            present = _table_names(cur)
            missing = sorted(required - present)
            if missing:
                raise RuntimeError(
                    "Persistence verification failed; missing tables: "
                    + ", ".join(missing)
                )

            cur.execute(
                """
                SELECT COUNT(*)
                FROM semantic_profiles
                WHERE profile_name='default' AND is_active=true
                """
            )
            default_profiles = int(cur.fetchone()[0])
            if default_profiles < 1:
                raise RuntimeError(
                    "Persistence verification failed: active default semantic "
                    "profile was not created"
                )

            cur.execute(
                "SELECT enforcement_mode FROM data_access_settings WHERE id=1"
            )
            row = cur.fetchone()
            if not row or row[0] not in ("permissive", "strict"):
                raise RuntimeError(
                    "Persistence verification failed: data_access_settings id=1 "
                    "is missing or invalid"
                )
            enforcement_mode = str(row[0])

            privilege_checks = []
            for table_name in (
                "semantic_profiles",
                "semantic_concepts",
                "semantic_metrics",
                "semantic_dimensions",
                "data_access_settings",
                "role_data_access",
                "user_data_access_overrides",
            ):
                cur.execute(
                    """
                    SELECT
                        has_table_privilege(%s, %s, 'SELECT')
                    AND has_table_privilege(%s, %s, 'INSERT')
                    AND has_table_privilege(%s, %s, 'UPDATE')
                    AND has_table_privilege(%s, %s, 'DELETE')
                    """,
                    (
                        runtime_user, f"public.{table_name}",
                        runtime_user, f"public.{table_name}",
                        runtime_user, f"public.{table_name}",
                        runtime_user, f"public.{table_name}",
                    ),
                )
                privilege_checks.append(bool(cur.fetchone()[0]))

            if not all(privilege_checks):
                raise RuntimeError(
                    f"Runtime privilege verification failed for {runtime_user}"
                )

            cur.execute(
                """
                SELECT COUNT(*)
                FROM information_schema.tables
                WHERE table_schema='public'
                  AND table_name = ANY(%s)
                """,
                (list(SEMANTIC_TABLES),),
            )
            semantic_count = int(cur.fetchone()[0])

            cur.execute(
                """
                SELECT COUNT(*)
                FROM information_schema.tables
                WHERE table_schema='public'
                  AND table_name = ANY(%s)
                """,
                (list(DATA_ACCESS_TABLES),),
            )
            data_access_count = int(cur.fetchone()[0])

        return {
            "semantic_tables": semantic_count,
            "data_access_tables": data_access_count,
            "enforcement_mode": enforcement_mode,
            "runtime_user": runtime_user,
        }
    finally:
        conn.close()


def _migrate_one(db_name: str) -> dict:
    _preflight(db_name)

    # Dependency order matters: role_data_access references semantic metrics
    # and dimensions, so semantic objects must exist first.
    for sql_path in MIGRATIONS:
        _run_sql_file(db_name, sql_path)

    _grant_runtime_access(db_name)
    return _verify(db_name)


def main() -> int:
    with platform_engine.connect() as connection:
        tenants = connection.execute(
            text(
                """
                SELECT id, name, industry, db_name, is_active
                FROM tenants
                ORDER BY name
                """
            )
        ).mappings().all()

    active = [t for t in tenants if t["is_active"]]
    print(f"Active tenants found: {len(active)}")

    failures = 0
    for tenant in tenants:
        if not tenant["is_active"]:
            print(f'SKIP inactive: {tenant["name"]}')
            continue

        try:
            status = _migrate_one(str(tenant["db_name"]))
            print(
                f'OK {tenant["name"]}: '
                f'db={tenant["db_name"]}, '
                f'semantic_tables={status["semantic_tables"]}/{len(SEMANTIC_TABLES)}, '
                f'data_access_tables={status["data_access_tables"]}/{len(DATA_ACCESS_TABLES)}, '
                f'enforcement_mode={status["enforcement_mode"]}, '
                f'runtime_user={status["runtime_user"]}, '
                f'runtime_access=OK'
            )
        except Exception as exc:
            failures += 1
            print(f'FAIL {tenant["name"]} ({tenant["db_name"]}): {exc}')

    if failures:
        print(f"Completed with {failures} tenant control-plane failure(s).")
        return 1

    print(
        "Tenant Semantic Layer and Data Access migration completed and "
        "verified successfully for all active tenant databases."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
