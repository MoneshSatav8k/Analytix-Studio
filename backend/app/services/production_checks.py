from __future__ import annotations
from app import config


def readiness_checks() -> list[dict]:
    checks = []

    platform_url = bool(getattr(config, "PLATFORM_DATABASE_URL", None))
    checks.append({"name":"platform_database","ok":platform_url})

    tenant_user = bool(getattr(config, "TENANT_DATABASE_USER", None))
    tenant_host = bool(getattr(config, "TENANT_DATABASE_HOST", None))
    checks.append({"name":"tenant_database_routing","ok":tenant_user and tenant_host})

    return checks


def is_ready() -> bool:
    return all(x["ok"] for x in readiness_checks())
