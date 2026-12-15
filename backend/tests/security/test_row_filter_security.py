from __future__ import annotations

import pytest

from app.services.data_access import DataAccessDenied, validate_row_filter_ast


def test_valid_single_row_filter():
    validate_row_filter_ast(
        {
            "logic": "and",
            "conditions": [
                {
                    "column_id": "11111111-1111-1111-1111-111111111111",
                    "operator": "eq",
                    "value": "West",
                }
            ],
        }
    )


def test_valid_multi_value_filter():
    validate_row_filter_ast(
        {
            "logic": "or",
            "conditions": [
                {
                    "column_id": "11111111-1111-1111-1111-111111111111",
                    "operator": "in",
                    "value": ["West", "East"],
                },
                {
                    "column_id": "22222222-2222-2222-2222-222222222222",
                    "operator": "is_not_null",
                },
            ],
        }
    )


@pytest.mark.parametrize(
    "payload",
    [
        {"sql": "region = 'West'"},
        {
            "column_id": "11111111-1111-1111-1111-111111111111",
            "operator": "raw_sql",
            "value": "1=1",
        },
        {
            "column_id": "11111111-1111-1111-1111-111111111111",
            "operator": "eq",
            "value": "West",
            "sql": "OR 1=1",
        },
        {
            "logic": "xor",
            "conditions": [
                {
                    "column_id": "11111111-1111-1111-1111-111111111111",
                    "operator": "eq",
                    "value": "West",
                }
            ],
        },
    ],
)
def test_raw_or_unsupported_filter_shapes_are_rejected(payload):
    with pytest.raises(DataAccessDenied):
        validate_row_filter_ast(payload)


def test_empty_in_list_is_rejected():
    with pytest.raises(DataAccessDenied):
        validate_row_filter_ast(
            {
                "column_id": "11111111-1111-1111-1111-111111111111",
                "operator": "in",
                "value": [],
            }
        )


def test_excessive_filter_depth_is_rejected():
    node = {
        "column_id": "11111111-1111-1111-1111-111111111111",
        "operator": "eq",
        "value": "West",
    }
    for _ in range(6):
        node = {"logic": "and", "conditions": [node]}

    with pytest.raises(DataAccessDenied):
        validate_row_filter_ast(node)
