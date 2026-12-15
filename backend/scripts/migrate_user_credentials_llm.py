"""Repair user_credentials schema for per-user LLM settings in all active tenant DBs.

Run from the backend folder:
    python scripts/migrate_user_credentials_llm.py

The migration uses PROVISIONER_DATABASE_URL (fallback PLATFORM_DATABASE_URL)
for DDL, never elevates the normal tenant runtime account, and verifies the
columns after commit using a fresh connection.
"""
from __future__ import annotations

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import psycopg2
from sqlalchemy import text
from sqlalchemy.engine import make_url

from app import config
from app.database import platform_engine


REQUIRED_COLUMNS = {
    "llm_mode": "TEXT",
    "llm_provider": "TEXT",
    "llm_api_key_secret_ref": "TEXT",
}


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


def _migrate_one(db_name: str) -> tuple[str, list[str]]:
    conn = _connect(db_name)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT current_user")
            migration_user = str(cur.fetchone()[0])

            cur.execute(
                """
                SELECT COUNT(*)
                FROM information_schema.tables
                WHERE table_schema='public'
                  AND table_name='user_credentials'
                """
            )
            if int(cur.fetchone()[0]) != 1:
                raise RuntimeError("public.user_credentials does not exist")

            for column_name, sql_type in REQUIRED_COLUMNS.items():
                # Identifiers are fixed constants in this script.
                cur.execute(
                    f'ALTER TABLE public.user_credentials '
                    f'ADD COLUMN IF NOT EXISTS "{column_name}" {sql_type}'
                )

        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    # Fresh-connection persistence verification.
    verify = _connect(db_name)
    try:
        with verify.cursor() as cur:
            cur.execute(
                """
                SELECT column_name
                FROM information_schema.columns
                WHERE table_schema='public'
                  AND table_name='user_credentials'
                  AND column_name = ANY(%s)
                ORDER BY column_name
                """,
                (list(REQUIRED_COLUMNS),),
            )
            found = [str(r[0]) for r in cur.fetchall()]
    finally:
        verify.close()

    missing = sorted(set(REQUIRED_COLUMNS) - set(found))
    if missing:
        raise RuntimeError(
            "Persistence verification failed; missing columns: "
            + ", ".join(missing)
        )

    return migration_user, found


def main() -> int:
    with platform_engine.connect() as connection:
        tenants = connection.execute(
            text(
                """
                SELECT name, db_name, is_active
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
            migration_user, found = _migrate_one(str(tenant["db_name"]))
            print(
                f'OK {tenant["name"]}: '
                f'db={tenant["db_name"]}, '
                f'columns={",".join(found)}, '
                f'migration_user={migration_user}'
            )
        except Exception as exc:
            failures += 1
            print(f'FAIL {tenant["name"]} ({tenant["db_name"]}): {exc}')

    if failures:
        print(f"Completed with {failures} tenant migration failure(s).")
        return 1

    print(
        "user_credentials LLM schema migration completed and verified "
        "successfully for all active tenant databases."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
