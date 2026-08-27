# SproutDB

**A database engine built from scratch — real on-disk B+tree, real page-based storage, no
SQLite underneath.**

Not a wrapper. `INSERT`, `SELECT`, `UPDATE`, `DELETE` go through a hand-written slotted-page
storage format and a B+tree with real node splitting, persisted to a single file you can
inspect yourself.

[![CI](https://github.com/Eddiegah/SproutDB/actions/workflows/ci.yml/badge.svg)](https://github.com/Eddiegah/SproutDB/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue?logo=python&logoColor=white)](pyproject.toml)

## Why build this instead of using SQLite

Because the point isn't the database — it's proving you understand what's *underneath* one.
Any web framework can call `sqlite3.connect()`. Implementing the storage engine yourself means
actually reasoning about: how do you fit variable-length rows into a fixed-size page without
wasting space? How does a B-tree route a search without holding the whole index in memory? What
actually happens on disk when a node overflows?

## How it works

```
CREATE TABLE / INSERT / SELECT / UPDATE / DELETE  (SQL text)
        |
lexer.py -> parser.py           tokenize, then recursive-descent parse into an AST
        |
executor.py                     AST -> B-tree operations (WHERE rowid = n -> point
        |                        lookup; anything else -> full scan + Python filter)
        |
btree.py                        B+tree: only leaves hold data, internal nodes are
        |                        pure routing, leaves linked for cheap range scans
        |
page.py                         slotted-page layout inside each 4KB page
        |
pager.py                        page allocation + read/write against one file
```

### The slotted page

Each 4096-byte page holds a 12-byte header, a slot array of 2-byte cell offsets (kept in sorted
key order), and the cells themselves packed from the *end* of the page backward:

```
[ header (12B) ][ slot array -> ][    free space    ][ <- cells, variable length ]
0               12               free_start          free_end                4096
```

This is the same technique SQLite and Postgres use — it's what lets a `TEXT` column of any
length share a page with fixed-size `INTEGER` rows without wasting space the way a fixed-record
layout would. See [`page.py`](sproutdb/page.py).

### The B+tree

Only leaf pages hold row data; internal pages are pure routing (key, child-page-id) pairs, and
leaves are linked via a `next-leaf` pointer so an ordered range scan never has to re-walk from
the root. Insert, delete, point lookup, and range scan are all real tree operations against the
page format above — see [`btree.py`](sproutdb/btree.py).

**Known, documented v1 limitation:** delete does not merge/rebalance underfull nodes. The tree
stays fully correct (every remaining key is still found, in order) but can become sparse after
heavy deletion — real engines reclaim that space, this one doesn't yet.

## Proof this actually works: a real bug, caught by testing

While building the first version of the split logic, [`test_btree.py`](tests/test_btree.py)'s
invariant checker — which walks the whole tree after a large randomized insert workload and
verifies every leaf's keys actually fall within the range its ancestors' routing claims —
caught a real, non-obvious bug: a path-tracking helper recorded, for a leaf being split,
"which of *my own* children did I route through" instead of "which slot in *my parent* points
to *me*." Those are different pieces of information, and using the wrong one silently corrupted
routing for any leaf that wasn't its parent's rightmost child — invisible in small tests, and
guaranteed to eventually scramble a real dataset.

```
key 1 on page 1 violates lower bound 3905
```

That's what the invariant checker printed. A `get()`/`scan()`-only test suite wouldn't
necessarily have caught this at small scale — it only reliably surfaces once enough splits
happen for a non-rightmost split to occur, which needed real data volume, not a handful of rows.
Fixed by tracking path steps as "how my *parent* reaches me," not "how *I* reach my child" (see
the [`_find_path` docstring](sproutdb/btree.py) for the full explanation). The fix is a 3-line
change; finding it took a proper stress test, which is exactly the point of writing one.

## Try it

```bash
python -m venv venv
./venv/Scripts/activate   # or source venv/bin/activate on macOS/Linux
pip install -e .

sproutdb mydata.db
```

```sql
sproutdb> CREATE TABLE users (name TEXT, age INTEGER);
Table 'users' created.
sproutdb> INSERT INTO users VALUES ('Alice', 30);
1 row(s) inserted.
sproutdb> SELECT * FROM users WHERE age > 25 ORDER BY age DESC;
rowid | name  | age
------+-------+----
1     | Alice | 30
sproutdb> .pages users
1 page(s)
```

Meta-commands: `.tables`, `.schema <table>`, `.pages <table>` (see how many pages a table's
B-tree actually uses — insert a few hundred rows and watch it grow), `.exit`.

## Development

```bash
pip install -r requirements-dev.txt
pytest -v
```

37 tests: page-level slotted-storage behavior, B-tree correctness (including the invariant
checker across 5,000-key randomized insert/delete workloads), the full SQL pipeline end to end,
and persistence across a real close/reopen of the file.

`debug_bisect.py` is the actual script used to hunt down the bug above — inserts keys one at a
time and runs the invariant checker after *every* insert, so a failure points at the exact
operation that broke something instead of a 5,000-key haystack:

```bash
python debug_bisect.py
```

## SQL support (v1)

```sql
CREATE TABLE t (col TYPE, ...)              -- TYPE: INTEGER | TEXT | REAL
INSERT INTO t [(col, ...)] VALUES (v, ...)  -- multiple value-tuples supported
SELECT (* | col, ...) FROM t
    [WHERE col OP value [AND col OP value]*]  -- OP: = != <> < > <= >=
    [ORDER BY col [ASC|DESC]]
    [LIMIT n]
UPDATE t SET col = v [, col = v]* [WHERE ...]
DELETE FROM t [WHERE ...]
```

Every table has an implicit auto-increment `rowid`, usable in `WHERE`/`ORDER BY` like any other
column — `WHERE rowid = n` is the one query shape that gets a true B-tree point lookup instead
of a full scan.

## Roadmap / explicitly out of scope for v1

- Write-ahead logging / crash recovery — a kill mid-write can corrupt the file; that's a known
  limitation, not a silent gap
- Transactions (`BEGIN`/`COMMIT`/`ROLLBACK`)
- Secondary indexes, `JOIN`s, aggregates (`COUNT`/`SUM`/...), subqueries
- Node merging/rebalancing on delete
- Network wire protocol / client-server mode — CLI and Python library only

## License

[MIT](LICENSE) © Edmund Eric Gah
