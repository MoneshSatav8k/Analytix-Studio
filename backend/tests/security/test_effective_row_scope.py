from __future__ import annotations

from app.services import data_access


USER_ID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
TABLE_ID = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"


def test_single_matching_row_filter_is_used(monkeypatch):
    rule = {
        "resource_type": "table",
        "table_id": TABLE_ID,
        "can_query": True,
        "row_filter_json": {
            "logic": "and",
            "conditions": [
                {
                    "column_id": "cccccccc-cccc-cccc-cccc-cccccccccccc",
                    "operator": "eq",
                    "value": "West",
                }
            ],
        },
    }
    monkeypatch.setattr(
        data_access,
        "_matching_query_rules",
        lambda db, user_id, resource_type, resource_id: [rule],
    )

    result = data_access.get_effective_row_filter(object(), USER_ID, TABLE_ID)
    assert result == rule["row_filter_json"]


def test_multiple_scoped_role_grants_are_combined_as_or(monkeypatch):
    west = {
        "row_filter_json": {
            "logic": "and",
            "conditions": [
                {
                    "column_id": "cccccccc-cccc-cccc-cccc-cccccccccccc",
                    "operator": "eq",
                    "value": "West",
                }
            ],
        }
    }
    east = {
        "row_filter_json": {
            "logic": "and",
            "conditions": [
                {
                    "column_id": "cccccccc-cccc-cccc-cccc-cccccccccccc",
                    "operator": "eq",
                    "value": "East",
                }
            ],
        }
    }
    monkeypatch.setattr(
        data_access,
        "_matching_query_rules",
        lambda db, user_id, resource_type, resource_id: [west, east],
    )

    result = data_access.get_effective_row_filter(object(), USER_ID, TABLE_ID)
    assert result["logic"] == "or"
    assert result["conditions"] == [west["row_filter_json"], east["row_filter_json"]]


def test_any_unfiltered_matching_grant_allows_all_rows(monkeypatch):
    scoped = {
        "row_filter_json": {
            "logic": "and",
            "conditions": [
                {
                    "column_id": "cccccccc-cccc-cccc-cccc-cccccccccccc",
                    "operator": "eq",
                    "value": "West",
                }
            ],
        }
    }
    unfiltered = {"row_filter_json": None}

    monkeypatch.setattr(
        data_access,
        "_matching_query_rules",
        lambda db, user_id, resource_type, resource_id: [scoped, unfiltered],
    )

    assert data_access.get_effective_row_filter(object(), USER_ID, TABLE_ID) is None
