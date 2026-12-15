"""Persist and verify the domain RBAC catalog for every active Analytix tenant.

Run from the backend directory:
    python scripts/migrate_domain_rbac.py

Why this version exists
-----------------------
An earlier migration opened an outer transaction by executing SELECT current_user
directly on an already-open SQLAlchemy Connection before the Session used it.
The Session then joined that external transaction. Its commit did not persist the
outer transaction, and connection.close() rolled the work back even though the
script printed OK.

This version lets the Session own its transaction from the first statement and
then verifies the committed result using a brand-new connection. It refuses to
print OK if role_key or the domain roles are not actually persisted.
"""
from __future__ import annotations

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from psycopg2 import sql as pg_sql

from app import config
from app.database import platform_engine
from app.services.role_catalog import (
    role_templates_for_industry,
    seed_domain_roles,
)


def _migration_url(db_name: str):
    raw = config.PROVISIONER_DATABASE_URL or config.PLATFORM_DATABASE_URL
    if not raw:
        raise RuntimeError(
            "PROVISIONER_DATABASE_URL or PLATFORM_DATABASE_URL must be configured"
        )
    return make_url(raw).set(database=db_name)



def _grant_runtime_rbac_access(engine) -> None:
    """Grant only the runtime privileges needed by the new RBAC tables.

    Existing tenant databases were provisioned before these tables existed.
    The tables are created by the privileged migration user, so old default
    privileges may not apply to them. Never make the runtime user an owner.
    """
    runtime_user = config.TENANT_DATABASE_USER
    if not runtime_user:
        raise RuntimeError("TENANT_DATABASE_USER is not configured")

    raw = engine.raw_connection()
    try:
        with raw.cursor() as cur:
            cur.execute(
                pg_sql.SQL(
                    "GRANT SELECT, INSERT, UPDATE, DELETE "
                    "ON TABLE public.user_feature_overrides TO {}"
                ).format(pg_sql.Identifier(runtime_user))
            )
            cur.execute(
                pg_sql.SQL(
                    "GRANT SELECT ON TABLE public.rbac_catalog_state TO {}"
                ).format(pg_sql.Identifier(runtime_user))
            )
        raw.commit()
    except Exception:
        raw.rollback()
        raise
    finally:
        raw.close()


def _verify_runtime_rbac_access(engine) -> bool:
    runtime_user = config.TENANT_DATABASE_USER
    with engine.connect() as verify:
        return bool(
            verify.execute(
                text("""
                    SELECT
                        has_table_privilege(:runtime_user, 'public.user_feature_overrides', 'SELECT')
                    AND has_table_privilege(:runtime_user, 'public.user_feature_overrides', 'INSERT')
                    AND has_table_privilege(:runtime_user, 'public.user_feature_overrides', 'UPDATE')
                    AND has_table_privilege(:runtime_user, 'public.user_feature_overrides', 'DELETE')
                    AND has_table_privilege(:runtime_user, 'public.rbac_catalog_state', 'SELECT')
                """),
                {"runtime_user": runtime_user},
            ).scalar_one()
        )

def _migrate_one_tenant(
    db_name: str,
    industry: str,
) -> tuple[dict, int, str, int, int]:
    engine = create_engine(_migration_url(db_name), pool_pre_ping=True)

    try:
        # IMPORTANT: Session is bound to the Engine, not to a Connection that
        # already has an externally-started transaction.
        with Session(engine) as session:
            migration_user = str(
                session.execute(text("SELECT current_user")).scalar_one()
            )

            result = seed_domain_roles(
                session,
                industry,
                migrate_legacy_team_member=True,
            )

            # seed_domain_roles() commits its work. Read the persisted admin
            # assignment count and commit this read transaction cleanly.
            admins = int(
                session.execute(text("""
                    SELECT COUNT(DISTINCT ur.user_id)
                    FROM user_roles ur
                    JOIN roles r ON r.id = ur.role_id
                    WHERE r.role_key = 'tenant_admin'
                """)).scalar_one()
            )
            session.commit()

        # Existing tenant DBs may have been created before the new RBAC
        # tables existed. Repair only the privileges required by the
        # restricted application runtime account.
        _grant_runtime_rbac_access(engine)

        # Verify using a completely fresh connection. This is the important
        # guard against another "printed OK but rolled back" migration.
        with engine.connect() as verify:
            column_exists = int(
                verify.execute(text("""
                    SELECT COUNT(*)
                    FROM information_schema.columns
                    WHERE table_schema='public'
                      AND table_name='roles'
                      AND column_name='role_key'
                """)).scalar_one()
            )

            persisted_roles = int(
                verify.execute(text("""
                    SELECT COUNT(*)
                    FROM public.roles
                    WHERE role_key IS NOT NULL
                """)).scalar_one()
            )

            total_roles = int(
                verify.execute(text("""
                    SELECT COUNT(*)
                    FROM public.roles
                """)).scalar_one()
            )

        runtime_access_ok = _verify_runtime_rbac_access(engine)
        expected_min = len(role_templates_for_industry(industry))

        if column_exists != 1:
            raise RuntimeError(
                "Persistence verification failed: public.roles.role_key "
                "does not exist after migration"
            )

        if persisted_roles < expected_min:
            raise RuntimeError(
                "Persistence verification failed: "
                f"expected at least {expected_min} built-in domain roles, "
                f"but only {persisted_roles} persisted"
            )

        if not runtime_access_ok:
            raise RuntimeError(
                "Runtime RBAC privilege verification failed for "
                f"{config.TENANT_DATABASE_USER}"
            )

        return result, admins, migration_user, persisted_roles, total_roles

    finally:
        engine.dispose()


def main() -> int:
    with platform_engine.connect() as connection:
        tenants = connection.execute(
            text("""
                SELECT id, name, industry, db_name, is_active
                FROM tenants
                ORDER BY name
            """)
        ).mappings().all()

    active = [t for t in tenants if t["is_active"]]
    print(f"Active tenants found: {len(active)}")

    failures = 0

    for tenant in tenants:
        if not tenant["is_active"]:
            print(f'SKIP inactive: {tenant["name"]}')
            continue

        try:
            (
                result,
                admins,
                migration_user,
                persisted_roles,
                total_roles,
            ) = _migrate_one_tenant(
                tenant["db_name"],
                tenant["industry"],
            )

            warning = (
                ""
                if admins
                else " | ACTION REQUIRED: assign a Tenant Admin"
            )

            print(
                f'OK {tenant["name"]}: '
                f'db={tenant["db_name"]}, '
                f'created_roles={result["created_roles"]}, '
                f'migrated_team_member_users={result["migrated_team_member_users"]}, '
                f'persistent_domain_roles={persisted_roles}, '
                f'total_roles={total_roles}, '
                f'tenant_admin_users={admins}, '
                f'migration_user={migration_user}, '
                f'runtime_rbac_user={config.TENANT_DATABASE_USER}, '
                f'runtime_rbac_access=OK'
                f'{warning}'
            )

        except Exception as exc:
            failures += 1
            print(
                f'FAIL {tenant["name"]} ({tenant["db_name"]}): {exc}'
            )

    if failures:
        print(f"Completed with {failures} tenant migration failure(s).")
        return 1

    print(
        "RBAC migration and persistence verification completed successfully "
        "for all active tenant databases."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
