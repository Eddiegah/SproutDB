from sproutdb.engine import Database


def test_data_survives_close_and_reopen(tmp_path):
    path = str(tmp_path / "persist.db")

    db1 = Database(path)
    db1.execute("CREATE TABLE users (name TEXT, age INTEGER)")
    db1.execute("INSERT INTO users VALUES ('Alice', 30)")
    db1.execute("INSERT INTO users VALUES ('Bob', 25)")
    db1.close()

    db2 = Database(path)
    result = db2.execute("SELECT * FROM users ORDER BY rowid")
    db2.close()

    assert result.rows == [[1, "Alice", 30], [2, "Bob", 25]]


def test_schema_survives_reopen(tmp_path):
    path = str(tmp_path / "persist2.db")

    db1 = Database(path)
    db1.execute("CREATE TABLE a (x INTEGER)")
    db1.execute("CREATE TABLE b (y TEXT)")
    db1.close()

    db2 = Database(path)
    assert db2.catalog.table_names() == ["a", "b"]
    db2.close()


def test_many_rows_and_a_close_reopen_survive_together(tmp_path):
    """Combines bulk inserts (forcing real page splits, so the table's own
    B-tree root very likely changes at least once) with a close/reopen, to
    make sure the catalog's tracked root_page_id was actually kept in sync -
    not just tested in isolation from real persistence."""
    path = str(tmp_path / "persist3.db")

    db1 = Database(path)
    db1.execute("CREATE TABLE items (label TEXT)")
    for i in range(800):
        db1.execute(f"INSERT INTO items VALUES ('item-{i}')")
    db1.close()

    db2 = Database(path)
    result = db2.execute("SELECT label FROM items ORDER BY rowid")
    db2.close()

    assert [r[0] for r in result.rows] == [f"item-{i}" for i in range(800)]
