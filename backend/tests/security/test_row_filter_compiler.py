from __future__ import annotations

import pytest

from app.services.semantic_query import SemanticQueryError, _compile_row_filter_ast


COLUMNS = {
    "11111111-1111-1111-1111-111111111111": {"physical_name": "region"},
    "22222222-2222-2222-2222-222222222222": {"physical_name": "branch_name"},
}


def test_compiler_uses_backend_physical_field_mapping():
    sql = _compile_row_filter_ast(
        {
            "column_id": "11111111-1111-1111-1111-111111111111",
            "operator": "eq",
            "value": "West",
        },
        columns_by_id=COLUMNS,
    )
    assert sql == "`region` = 'West'"


def test_compiler_escapes_single_quotes_in_values():
    sql = _compile_row_filter_ast(
        {
            "column_id": "22222222-2222-2222-2222-222222222222",
            "operator": "eq",
            "value": "Manager's Branch",
        },
        columns_by_id=COLUMNS,
    )
    assert "Manager''s Branch" in sql


def test_compiler_rejects_removed_or_wrong_dataset_field():
    with pytest.raises(SemanticQueryError):
        _compile_row_filter_ast(
            {
                "column_id": "99999999-9999-9999-9999-999999999999",
                "operator": "eq",
                "value": "West",
            },
            columns_by_id=COLUMNS,
        )


def test_compiler_combines_nested_conditions():
    sql = _compile_row_filter_ast(
        {
            "logic": "and",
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
        },
        columns_by_id=COLUMNS,
    )
    assert "`region` IN ('West', 'East')" in sql
    assert "`branch_name` IS NOT NULL" in sql
    assert " AND " in sql
