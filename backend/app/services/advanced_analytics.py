from __future__ import annotations
import math
from statistics import mean, pstdev
from typing import Iterable


def moving_average(values: list[float], window: int = 3) -> list[float | None]:
    window = max(1, window)
    result: list[float | None] = []
    for i in range(len(values)):
        if i + 1 < window:
            result.append(None)
        else:
            result.append(round(mean(values[i-window+1:i+1]), 6))
    return result


def zscore_anomalies(values: list[float], threshold: float = 3.0) -> list[dict]:
    if len(values) < 3:
        return []
    mu = mean(values)
    sigma = pstdev(values)
    if sigma == 0:
        return []
    found = []
    for i, value in enumerate(values):
        z = (value - mu) / sigma
        if abs(z) >= threshold:
            found.append({"index": i, "value": value, "zscore": round(z, 3)})
    return found


def linear_forecast(values: list[float], periods: int = 3) -> dict:
    if len(values) < 2:
        return {"forecast": [], "slope": None}
    n = len(values)
    xs = list(range(n))
    xbar, ybar = mean(xs), mean(values)
    denom = sum((x-xbar)**2 for x in xs)
    slope = 0.0 if denom == 0 else sum((x-xbar)*(y-ybar) for x,y in zip(xs, values)) / denom
    intercept = ybar - slope*xbar
    forecast = [round(intercept + slope*(n+i), 6) for i in range(periods)]
    return {"forecast": forecast, "slope": round(slope, 6)}
