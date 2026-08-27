"""AST -> B-tree operations.

`WHERE rowid = <n>` gets a real B-tree point lookup; every other WHERE
clause does a full table scan with the filter applied in Python. That's an
honest, common starting point (it's exactly what a real engine falls back
to when there's no matching secondary index) and keeps v1 scope bounded
while the B-tree still does genuine, real work: ordered iteration, point
lookups, and page splits.
"""

from __future__ import annotations

from dataclasses import dataclass

from sproutdb.btree import BTree
from sproutdb.catalog import Catalog
from sproutdb.pager import Pager
from sproutdb.parser import Condition, CreateTable, Delete, Insert, Select, Update
from sproutdb.serialize import TYPE_NAMES, decode_row, encode_row

_OPS = {
    "=": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
    "<>": lambda a, b: a != b,
    "<": lambda a, b: a is not None and b is not None and a < b,
    ">": lambda a, b: a is not None and b is not None and a > b,
    "<=": lambda a, b: a is not None and b is not None and a <= b,
    ">=": lambda a, b: a is not None and b is not None and a >= b,
}


@dataclass
class ExecutionResult:
    columns: list[str]
    rows: list[list]
    message: str


class ExecutionError(Exception):
    pass


def execute(stmt, pager: Pager, catalog: Catalog) -> ExecutionResult:
    if isinstance(stmt, CreateTable):
        return _execute_create_table(stmt, catalog)
    if isinstance(stmt, Insert):
        return _execute_insert(stmt, pager, catalog)
    if isinstance(stmt, Select):
        return _execute_select(stmt, pager, catalog)
    if isinstance(stmt, Update):
        return _execute_update(stmt, pager, catalog)
    if isinstance(stmt, Delete):
        return _execute_delete(stmt, pager, catalog)
    raise ExecutionError(f"unsupported statement type {type(stmt).__name__}")


def _table_info(catalog: Catalog, name: str) -> dict:
    info = catalog.get_table(name)
    if info is None:
        raise ExecutionError(f"no such table: {name}")
    return info


def _column_names(info: dict) -> list[str]:
    return [c[0] for c in info["columns"]]


def _column_types(info: dict) -> list[int]:
    return [TYPE_NAMES[c[1]] for c in info["columns"]]


def _execute_create_table(stmt: CreateTable, catalog: Catalog) -> ExecutionResult:
    catalog.create_table(stmt.table, stmt.columns)
    return ExecutionResult([], [], f"Table {stmt.table!r} created.")


def _execute_insert(stmt: Insert, pager: Pager, catalog: Catalog) -> ExecutionResult:
    info = _table_info(catalog, stmt.table)
    all_columns = _column_names(info)
    col_types = _column_types(info)
    tree = BTree(pager, info["root_page_id"])

    for row_values in stmt.rows:
        if stmt.columns is None:
            if len(row_values) != len(all_columns):
                raise ExecutionError(
                    f"table {stmt.table!r} has {len(all_columns)} columns, got {len(row_values)} values"
                )
            ordered_values = row_values
        else:
            ordered_values = [None] * len(all_columns)
            for col_name, value in zip(stmt.columns, row_values):
                if col_name not in all_columns:
                    raise ExecutionError(f"no such column: {col_name}")
                ordered_values[all_columns.index(col_name)] = value

        rowid = catalog.next_rowid(stmt.table)
        payload = encode_row(ordered_values, col_types)
        tree.insert(rowid, payload)

    catalog.save_table_root(stmt.table, tree.root_page_id)
    return ExecutionResult([], [], f"{len(stmt.rows)} row(s) inserted.")


def _matches(where: list[Condition], row_dict: dict) -> bool:
    for cond in where:
        if cond.column not in row_dict:
            raise ExecutionError(f"no such column: {cond.column}")
        if not _OPS[cond.op](row_dict[cond.column], cond.value):
            return False
    return True


def _rowid_equality_fast_path(where: list[Condition]) -> int | None:
    if len(where) == 1 and where[0].column == "rowid" and where[0].op == "=":
        return where[0].value
    return None


def _iter_matching_rows(tree: BTree, info: dict, where: list[Condition]):
    """Yields (rowid, row_dict) for every row matching `where`."""
    names = _column_names(info)
    fast_key = _rowid_equality_fast_path(where)

    if fast_key is not None:
        payload = tree.get(fast_key)
        if payload is not None:
            row = dict(zip(names, decode_row(payload, len(names))))
            row["rowid"] = fast_key
            yield fast_key, row
        return

    for rowid, payload in tree.scan():
        row = dict(zip(names, decode_row(payload, len(names))))
        row["rowid"] = rowid
        if _matches(where, row):
            yield rowid, row


def _execute_select(stmt: Select, pager: Pager, catalog: Catalog) -> ExecutionResult:
    info = _table_info(catalog, stmt.table)
    tree = BTree(pager, info["root_page_id"])

    all_columns = ["rowid"] + _column_names(info)
    result_columns = stmt.columns if stmt.columns is not None else all_columns
    for c in result_columns:
        if c not in all_columns:
            raise ExecutionError(f"no such column: {c}")

    # Keep full row dicts (all columns, not just the projected ones) through
    # sorting, so `ORDER BY rowid` works even when `rowid` isn't selected -
    # same as real SQL, which doesn't require the sort key to be projected.
    matched = [row for _, row in _iter_matching_rows(tree, info, stmt.where)]

    if stmt.order_by:
        col, direction = stmt.order_by
        if col not in all_columns:
            raise ExecutionError(f"no such column: {col}")
        matched.sort(key=lambda r: (r[col] is None, r[col]), reverse=(direction == "DESC"))

    rows = [[row[c] for c in result_columns] for row in matched]

    if stmt.limit is not None:
        rows = rows[: int(stmt.limit)]

    return ExecutionResult(result_columns, rows, f"{len(rows)} row(s) returned.")


def _execute_update(stmt: Update, pager: Pager, catalog: Catalog) -> ExecutionResult:
    info = _table_info(catalog, stmt.table)
    tree = BTree(pager, info["root_page_id"])
    col_types = dict(zip(_column_names(info), _column_types(info)))
    all_columns = _column_names(info)

    for col, _ in stmt.assignments:
        if col not in all_columns:
            raise ExecutionError(f"no such column: {col}")

    matches = list(_iter_matching_rows(tree, info, stmt.where))
    for rowid, row in matches:
        for col, value in stmt.assignments:
            row[col] = value
        ordered_values = [row[c] for c in all_columns]
        new_payload = encode_row(ordered_values, [col_types[c] for c in all_columns])
        tree.update(rowid, new_payload)

    catalog.save_table_root(stmt.table, tree.root_page_id)
    return ExecutionResult([], [], f"{len(matches)} row(s) updated.")


def _execute_delete(stmt: Delete, pager: Pager, catalog: Catalog) -> ExecutionResult:
    info = _table_info(catalog, stmt.table)
    tree = BTree(pager, info["root_page_id"])

    # Collect matching rowids fully before deleting - mutating the leaf
    # chain while a scan() generator is mid-iteration over it isn't safe.
    matching_rowids = [rowid for rowid, _ in _iter_matching_rows(tree, info, stmt.where)]
    for rowid in matching_rowids:
        tree.delete(rowid)

    catalog.save_table_root(stmt.table, tree.root_page_id)
    return ExecutionResult([], [], f"{len(matching_rowids)} row(s) deleted.")
