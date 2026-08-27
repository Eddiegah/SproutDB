"""The public entry point: `Database(path).execute(sql)`."""

from __future__ import annotations

from sproutdb.catalog import Catalog
from sproutdb.executor import ExecutionResult, execute
from sproutdb.pager import Pager
from sproutdb.parser import parse


class Database:
    def __init__(self, path: str):
        self.pager = Pager(path)
        self.catalog = Catalog(self.pager)

    def execute(self, sql: str) -> ExecutionResult:
        stmt = parse(sql)
        return execute(stmt, self.pager, self.catalog)

    def close(self) -> None:
        self.pager.close()

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()
