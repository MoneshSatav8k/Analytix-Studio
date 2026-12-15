from __future__ import annotations
import csv
from pathlib import Path
from app.data_sources.base import DataSourceProvider, QueryResult


class CsvProvider(DataSourceProvider):
    source_type = "csv"

    def __init__(self, path: str):
        self.path = Path(path)

    def test_connection(self) -> dict:
        return {"ok": self.path.exists() and self.path.is_file()}

    def discover(self) -> dict:
        with self.path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            header = next(reader, [])
        return {"columns": header}

    def validate_query(self, query: str) -> None:
        raise ValueError("CSV uses semantic operations, not raw SQL.")

    def execute_query(self, query: str) -> QueryResult:
        raise ValueError("Use the file semantic execution path for CSV sources.")
