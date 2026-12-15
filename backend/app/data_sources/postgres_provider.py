from __future__ import annotations
import time
from sqlalchemy import create_engine, text
from app.data_sources.base import DataSourceProvider, QueryResult


class PostgreSQLProvider(DataSourceProvider):
    source_type = "postgresql"

    def __init__(self, url: str):
        self.engine = create_engine(url, pool_pre_ping=True)

    def test_connection(self) -> dict:
        with self.engine.connect() as c:
            value = c.execute(text("SELECT 1")).scalar()
        return {"ok": value == 1}

    def discover(self) -> dict:
        with self.engine.connect() as c:
            rows = c.execute(text("""
                SELECT table_schema, table_name
                FROM information_schema.tables
                WHERE table_schema NOT IN ('pg_catalog','information_schema')
                ORDER BY table_schema, table_name
            """)).mappings().all()
        return {"tables": [dict(r) for r in rows]}

    def validate_query(self, query: str) -> None:
        normalized = query.strip().lower()
        if not normalized.startswith(("select ", "with ")):
            raise ValueError("Only read-only SELECT/CTE queries are allowed.")

    def execute_query(self, query: str) -> QueryResult:
        self.validate_query(query)
        start = time.time()
        with self.engine.connect() as c:
            result = c.execute(text(query))
            columns = list(result.keys())
            rows = [list(r) for r in result.fetchmany(500)]
        return QueryResult(columns, rows, len(rows), self.source_type, int((time.time()-start)*1000))
