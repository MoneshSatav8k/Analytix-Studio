from __future__ import annotations
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    source_type: str
    execution_ms: int | None = None
    freshness: str | None = None


class DataSourceProvider(ABC):
    source_type: str

    @abstractmethod
    def test_connection(self) -> dict: ...

    @abstractmethod
    def discover(self) -> dict: ...

    @abstractmethod
    def validate_query(self, query: str) -> None: ...

    @abstractmethod
    def execute_query(self, query: str) -> QueryResult: ...

    def capabilities(self) -> set[str]:
        return {"sql", "metadata"}
