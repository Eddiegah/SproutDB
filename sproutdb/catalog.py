"""Schema storage: table name -> {columns, root page id, next rowid}.

The catalog itself lives in a single B-tree (allocated once, page 1, right
after the header page) - but rather than inventing a string-keyed B-tree
just for this, the whole catalog is stored as one JSON blob in a single row
at key=0. Simpler, and the catalog is tiny (a handful of table definitions)
so there's no real cost to treating it as one document instead of many rows.
"""

from __future__ import annotations

import json

from sproutdb.btree import BTree
from sproutdb.pager import Pager

_CATALOG_KEY = 0


class TableExistsError(Exception):
    pass


class NoSuchTableError(Exception):
    pass


class Catalog:
    def __init__(self, pager: Pager):
        self.pager = pager
        if pager.catalog_root == 0:
            tree = BTree.create(pager)
            tree.insert(_CATALOG_KEY, json.dumps({}).encode())
            pager.catalog_root = tree.root_page_id
            self._tree = tree
        else:
            self._tree = BTree(pager, pager.catalog_root)

    def _load(self) -> dict:
        raw = self._tree.get(_CATALOG_KEY)
        return json.loads(raw.decode()) if raw else {}

    def _save(self, data: dict) -> None:
        self._tree.update(_CATALOG_KEY, json.dumps(data).encode())
        if self._tree.root_page_id != self.pager.catalog_root:
            self.pager.catalog_root = self._tree.root_page_id

    def create_table(self, name: str, columns: list[tuple[str, str]]) -> None:
        data = self._load()
        if name in data:
            raise TableExistsError(name)
        table_tree = BTree.create(self.pager)
        data[name] = {
            "columns": columns,  # [[col_name, type_name], ...]
            "root_page_id": table_tree.root_page_id,
            "next_rowid": 1,
        }
        self._save(data)

    def get_table(self, name: str) -> dict | None:
        return self._load().get(name)

    def table_names(self) -> list[str]:
        return sorted(self._load().keys())

    def save_table_root(self, name: str, root_page_id: int) -> None:
        data = self._load()
        if name not in data:
            raise NoSuchTableError(name)
        data[name]["root_page_id"] = root_page_id
        self._save(data)

    def next_rowid(self, name: str) -> int:
        data = self._load()
        if name not in data:
            raise NoSuchTableError(name)
        rowid = data[name]["next_rowid"]
        data[name]["next_rowid"] = rowid + 1
        self._save(data)
        return rowid
