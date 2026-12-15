from __future__ import annotations
from typing import Callable
from app.data_sources.base import DataSourceProvider

_FACTORIES: dict[str, Callable[..., DataSourceProvider]] = {}


def register(source_type: str, factory: Callable[..., DataSourceProvider]) -> None:
    _FACTORIES[source_type.lower()] = factory


def create(source_type: str, **kwargs) -> DataSourceProvider:
    key = source_type.lower()
    if key not in _FACTORIES:
        raise ValueError(f"Unsupported data source: {source_type}")
    return _FACTORIES[key](**kwargs)


def supported_sources() -> list[str]:
    return sorted(_FACTORIES)
