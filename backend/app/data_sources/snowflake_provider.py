from __future__ import annotations
from app.data_sources.base import DataSourceProvider, QueryResult


class SnowflakeProvider(DataSourceProvider):
    source_type = "snowflake"

    def __init__(self, **config):
        self.config = config

    def _connect(self):
        try:
            import snowflake.connector
        except ImportError as exc:
            raise RuntimeError("Install snowflake-connector-python to enable Snowflake.") from exc
        return snowflake.connector.connect(**self.config)

    def test_connection(self) -> dict:
        c = self._connect()
        try:
            cur = c.cursor()
            cur.execute("SELECT 1")
            return {"ok": cur.fetchone()[0] == 1}
        finally:
            c.close()

    def discover(self) -> dict:
        return {"status": "connected", "note": "Catalog/schema discovery is available after connection configuration."}

    def validate_query(self, query: str) -> None:
        if not query.strip().lower().startswith(("select ", "with ")):
            raise ValueError("Only read-only queries are allowed.")

    def execute_query(self, query: str) -> QueryResult:
        self.validate_query(query)
        c = self._connect()
        try:
            cur = c.cursor()
            cur.execute(query)
            columns = [d[0] for d in cur.description]
            rows = [list(r) for r in cur.fetchmany(500)]
            return QueryResult(columns, rows, len(rows), self.source_type)
        finally:
            c.close()
