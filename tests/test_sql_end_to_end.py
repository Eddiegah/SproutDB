import pytest

from sproutdb.engine import Database


@pytest.fixture
def db(tmp_path):
    database = Database(str(tmp_path / "test.db"))
    yield database
    database.close()


def test_create_table_and_empty_select(db):
    db.execute("CREATE TABLE users (name TEXT, age INTEGER)")
    result = db.execute("SELECT * FROM users")
    assert result.columns == ["rowid", "name", "age"]
    assert result.rows == []


def test_insert_and_select_star(db):
    db.execute("CREATE TABLE users (name TEXT, age INTEGER)")
    db.execute("INSERT INTO users VALUES ('Alice', 30)")
    db.execute("INSERT INTO users VALUES ('Bob', 25)")

    result = db.execute("SELECT * FROM users")

    assert result.rows == [[1, "Alice", 30], [2, "Bob", 25]]


def test_insert_with_explicit_column_list(db):
    db.execute("CREATE TABLE users (name TEXT, age INTEGER)")
    db.execute("INSERT INTO users (age, name) VALUES (30, 'Alice')")

    result = db.execute("SELECT name, age FROM users")

    assert result.rows == [["Alice", 30]]


def test_select_specific_columns(db):
    db.execute("CREATE TABLE users (name TEXT, age INTEGER)")
    db.execute("INSERT INTO users VALUES ('Alice', 30)")

    result = db.execute("SELECT name FROM users")

    assert result.columns == ["name"]
    assert result.rows == [["Alice"]]


def test_where_equality_filters_rows(db):
    db.execute("CREATE TABLE users (name TEXT, age INTEGER)")
    db.execute("INSERT INTO users VALUES ('Alice', 30)")
    db.execute("INSERT INTO users VALUES ('Bob', 25)")

    result = db.execute("SELECT name FROM users WHERE age = 25")

    assert result.rows == [["Bob"]]


def test_where_rowid_equality_uses_fast_path_and_still_works(db):
    db.execute("CREATE TABLE users (name TEXT, age INTEGER)")
    db.execute("INSERT INTO users VALUES ('Alice', 30)")
    db.execute("INSERT INTO users VALUES ('Bob', 25)")

    result = db.execute("SELECT name FROM users WHERE rowid = 2")

    assert result.rows == [["Bob"]]


def test_where_with_comparison_and_and(db):
    db.execute("CREATE TABLE users (name TEXT, age INTEGER)")
    for name, age in [("Alice", 30), ("Bob", 25), ("Carol", 40), ("Dave", 22)]:
        db.execute(f"INSERT INTO users VALUES ('{name}', {age})")

    result = db.execute("SELECT name FROM users WHERE age > 24 AND age < 35")

    assert sorted(r[0] for r in result.rows) == ["Alice", "Bob"]


def test_order_by_desc_and_limit(db):
    db.execute("CREATE TABLE users (name TEXT, age INTEGER)")
    for name, age in [("Alice", 30), ("Bob", 25), ("Carol", 40)]:
        db.execute(f"INSERT INTO users VALUES ('{name}', {age})")

    result = db.execute("SELECT name, age FROM users ORDER BY age DESC LIMIT 2")

    assert result.rows == [["Carol", 40], ["Alice", 30]]


def test_update_changes_matching_rows_only(db):
    db.execute("CREATE TABLE users (name TEXT, age INTEGER)")
    db.execute("INSERT INTO users VALUES ('Alice', 30)")
    db.execute("INSERT INTO users VALUES ('Bob', 25)")

    db.execute("UPDATE users SET age = 31 WHERE name = 'Alice'")

    result = db.execute("SELECT name, age FROM users ORDER BY name")
    assert result.rows == [["Alice", 31], ["Bob", 25]]


def test_delete_removes_matching_rows_only(db):
    db.execute("CREATE TABLE users (name TEXT, age INTEGER)")
    db.execute("INSERT INTO users VALUES ('Alice', 30)")
    db.execute("INSERT INTO users VALUES ('Bob', 25)")

    db.execute("DELETE FROM users WHERE name = 'Bob'")

    result = db.execute("SELECT name FROM users")
    assert result.rows == [["Alice"]]


def test_null_values_round_trip(db):
    db.execute("CREATE TABLE users (name TEXT, age INTEGER)")
    db.execute("INSERT INTO users VALUES ('Alice', NULL)")

    result = db.execute("SELECT age FROM users")
    assert result.rows == [[None]]


def test_real_column_type(db):
    db.execute("CREATE TABLE measurements (label TEXT, value REAL)")
    db.execute("INSERT INTO measurements VALUES ('pi', 3.14159)")

    result = db.execute("SELECT value FROM measurements")
    assert result.rows[0][0] == pytest.approx(3.14159)


def test_select_from_nonexistent_table_raises():
    from sproutdb.executor import ExecutionError

    import tempfile
    import os

    fd, path = tempfile.mkstemp()
    os.close(fd)
    os.remove(path)
    db = Database(path)
    try:
        with pytest.raises(ExecutionError):
            db.execute("SELECT * FROM nope")
    finally:
        db.close()


def test_bulk_insert_and_select_forces_real_btree_splits(db):
    db.execute("CREATE TABLE items (label TEXT, value INTEGER)")
    for i in range(500):
        db.execute(f"INSERT INTO items VALUES ('item-{i}', {i})")

    result = db.execute("SELECT value FROM items WHERE value >= 490")
    assert sorted(r[0] for r in result.rows) == list(range(490, 500))
