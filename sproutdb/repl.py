"""Interactive CLI, in the spirit of `sqlite3`'s own shell."""

from __future__ import annotations

import sys

from sproutdb.btree import BTree
from sproutdb.engine import Database
from sproutdb.executor import ExecutionError
from sproutdb.lexer import LexError
from sproutdb.parser import ParseError

BANNER = "SproutDB - type SQL, or .help for meta-commands. Ctrl-D / .exit to quit."


def _print_table(columns: list[str], rows: list[list]) -> None:
    if not columns:
        return
    widths = [len(c) for c in columns]
    str_rows = [[("" if v is None else str(v)) for v in row] for row in rows]
    for row in str_rows:
        for i, v in enumerate(row):
            widths[i] = max(widths[i], len(v))

    def fmt_row(values):
        return " | ".join(v.ljust(widths[i]) for i, v in enumerate(values))

    print(fmt_row(columns))
    print("-+-".join("-" * w for w in widths))
    for row in str_rows:
        print(fmt_row(row))


def _handle_meta_command(db: Database, command: str) -> bool:
    """Returns True if `command` was a recognized meta-command (handled)."""
    parts = command.split()
    name = parts[0]

    if name in (".exit", ".quit"):
        db.close()
        sys.exit(0)

    if name == ".help":
        print(".tables            list tables")
        print(".schema <table>    show a table's columns")
        print(".pages <table>     show how many pages the table's B-tree uses")
        print(".exit / .quit      quit")
        return True

    if name == ".tables":
        for t in db.catalog.table_names():
            print(t)
        return True

    if name == ".schema":
        if len(parts) != 2:
            print("usage: .schema <table>")
            return True
        info = db.catalog.get_table(parts[1])
        if info is None:
            print(f"no such table: {parts[1]}")
            return True
        print("rowid INTEGER  (implicit primary key)")
        for col_name, col_type in info["columns"]:
            print(f"{col_name} {col_type}")
        return True

    if name == ".pages":
        if len(parts) != 2:
            print("usage: .pages <table>")
            return True
        info = db.catalog.get_table(parts[1])
        if info is None:
            print(f"no such table: {parts[1]}")
            return True
        tree = BTree(db.pager, info["root_page_id"])
        print(f"{len(tree.page_ids())} page(s)")
        return True

    return False


def run(db_path: str) -> None:
    db = Database(db_path)
    print(BANNER)
    while True:
        try:
            line = input("sproutdb> ").strip()
        except EOFError:
            print()
            break
        if not line:
            continue
        if line.startswith("."):
            if not _handle_meta_command(db, line):
                print(f"unknown meta-command: {line} (try .help)")
            continue
        try:
            result = db.execute(line)
            if result.columns:
                _print_table(result.columns, result.rows)
            else:
                print(result.message)
        except (ParseError, LexError, ExecutionError) as e:
            print(f"Error: {e}")
    db.close()


def main() -> None:
    if len(sys.argv) != 2:
        print("usage: sproutdb <database-file>")
        sys.exit(1)
    run(sys.argv[1])


if __name__ == "__main__":
    main()
