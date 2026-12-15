from __future__ import annotations
from dataclasses import dataclass
from typing import Any


class CrossSourcePlanningError(Exception):
    pass


@dataclass
class SourceResult:
    source_key: str
    columns: list[str]
    rows: list[list[Any]]


def validate_join_keys(left: SourceResult, right: SourceResult, left_key: str, right_key: str) -> None:
    if left_key not in left.columns or right_key not in right.columns:
        raise CrossSourcePlanningError("Cross-source join key is unavailable.")
    if not left.rows or not right.rows:
        raise CrossSourcePlanningError("Cross-source join requires non-empty governed results.")


def local_hash_join(
    left: SourceResult, right: SourceResult, *,
    left_key: str, right_key: str, max_rows: int = 5000,
) -> SourceResult:
    validate_join_keys(left, right, left_key, right_key)
    if len(left.rows) > max_rows or len(right.rows) > max_rows:
        raise CrossSourcePlanningError("Cross-source local join exceeds governed row limits.")

    li = left.columns.index(left_key)
    ri = right.columns.index(right_key)
    index: dict[str, list[list[Any]]] = {}
    for row in right.rows:
        index.setdefault(str(row[ri]), []).append(row)

    output = []
    for lrow in left.rows:
        for rrow in index.get(str(lrow[li]), []):
            output.append(lrow + rrow)
            if len(output) >= max_rows:
                break
    return SourceResult(
        source_key=f"{left.source_key}+{right.source_key}",
        columns=[f"left.{c}" for c in left.columns] + [f"right.{c}" for c in right.columns],
        rows=output,
    )
