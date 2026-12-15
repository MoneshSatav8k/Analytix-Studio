from __future__ import annotations

from app.services import data_access
from app.services.data_access import ResourceRef


USER_ID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
RESOURCE_ID = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"


def _patch_common(monkeypatch, *, user_rules, role_rules, mode="strict"):
    monkeypatch.setattr(
        data_access,
        "_resource_lineage",
        lambda db, resource_type, resource_id: ResourceRef(
            resource_type,
            table_id=RESOURCE_ID if resource_type == "table" else None,
        ),
    )
    monkeypatch.setattr(data_access, "_user_rules", lambda db, user_id: user_rules)
    monkeypatch.setattr(data_access, "_role_rules", lambda db, user_id: role_rules)
    monkeypatch.setattr(data_access, "get_enforcement_mode", lambda db: mode)


def test_explicit_user_deny_wins_over_role_allow(monkeypatch):
    _patch_common(
        monkeypatch,
        user_rules=[
            {
                "effect": "deny",
                "resource_type": "table",
                "table_id": RESOURCE_ID,
                "can_query": True,
            }
        ],
        role_rules=[
            {
                "resource_type": "table",
                "table_id": RESOURCE_ID,
                "can_query": True,
            }
        ],
    )

    assert data_access.is_resource_allowed(
        object(), USER_ID, "table", RESOURCE_ID, operation="query"
    ) is False


def test_explicit_user_allow_wins_when_no_deny(monkeypatch):
    _patch_common(
        monkeypatch,
        user_rules=[
            {
                "effect": "allow",
                "resource_type": "table",
                "table_id": RESOURCE_ID,
                "can_query": True,
            }
        ],
        role_rules=[],
    )

    assert data_access.is_resource_allowed(
        object(), USER_ID, "table", RESOURCE_ID, operation="query"
    ) is True


def test_role_grant_allows_query(monkeypatch):
    _patch_common(
        monkeypatch,
        user_rules=[],
        role_rules=[
            {
                "resource_type": "table",
                "table_id": RESOURCE_ID,
                "can_query": True,
            }
        ],
    )

    assert data_access.is_resource_allowed(
        object(), USER_ID, "table", RESOURCE_ID, operation="query"
    ) is True


def test_strict_mode_denies_ungranted_resource(monkeypatch):
    _patch_common(monkeypatch, user_rules=[], role_rules=[], mode="strict")

    assert data_access.is_resource_allowed(
        object(), USER_ID, "table", RESOURCE_ID, operation="query"
    ) is False


def test_permissive_mode_allows_ungranted_resource(monkeypatch):
    _patch_common(monkeypatch, user_rules=[], role_rules=[], mode="permissive")

    assert data_access.is_resource_allowed(
        object(), USER_ID, "table", RESOURCE_ID, operation="query"
    ) is True


def test_query_permission_does_not_implicitly_allow_detail(monkeypatch):
    _patch_common(
        monkeypatch,
        user_rules=[],
        role_rules=[
            {
                "resource_type": "table",
                "table_id": RESOURCE_ID,
                "can_query": True,
                "can_view_detail": False,
            }
        ],
        mode="strict",
    )

    assert data_access.is_resource_allowed(
        object(), USER_ID, "table", RESOURCE_ID, operation="query"
    ) is True
    assert data_access.is_resource_allowed(
        object(), USER_ID, "table", RESOURCE_ID, operation="detail"
    ) is False


def test_query_permission_does_not_implicitly_allow_export(monkeypatch):
    _patch_common(
        monkeypatch,
        user_rules=[],
        role_rules=[
            {
                "resource_type": "table",
                "table_id": RESOURCE_ID,
                "can_query": True,
                "can_export": False,
            }
        ],
        mode="strict",
    )

    assert data_access.is_resource_allowed(
        object(), USER_ID, "table", RESOURCE_ID, operation="query"
    ) is True
    assert data_access.is_resource_allowed(
        object(), USER_ID, "table", RESOURCE_ID, operation="export"
    ) is False
