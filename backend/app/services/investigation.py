from __future__ import annotations
from typing import Any


def contribution_analysis(columns: list[str], rows: list[list[Any]], value_index: int) -> dict:
    values = []
    total = 0.0
    for row in rows:
        try:
            value = float(row[value_index] or 0)
        except (TypeError, ValueError, IndexError):
            value = 0.0
        total += value
        values.append((row, value))

    ranked = sorted(values, key=lambda x: abs(x[1]), reverse=True)
    contributors = []
    for row, value in ranked[:10]:
        share = (value / total * 100.0) if total else 0.0
        contributors.append({"row": row, "value": value, "share_pct": round(share, 2)})
    return {"total": total, "contributors": contributors}


def trend_direction(values: list[float]) -> dict:
    if len(values) < 2:
        return {"direction": "insufficient_data", "change_pct": None}
    first, last = values[0], values[-1]
    change = None if first == 0 else ((last - first) / abs(first)) * 100.0
    direction = "up" if last > first else "down" if last < first else "flat"
    return {"direction": direction, "change_pct": None if change is None else round(change, 2)}


def suggest_investigations(columns: list[str], rows: list[list[Any]]) -> list[str]:
    if not columns:
        return []
    suggestions = []
    if len(columns) >= 2:
        suggestions.append(f"Break down {columns[-1]} by {columns[0]}")
        suggestions.append(f"Compare the strongest and weakest {columns[0]} values")
    suggestions.append("Compare the current result with the previous period")
    suggestions.append("Check for unusual changes or outliers")
    return suggestions
