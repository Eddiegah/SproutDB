import os
import random

import pytest

from sproutdb.btree import BTree
from sproutdb.page import decode_internal_cell
from sproutdb.pager import Pager


@pytest.fixture
def pager(tmp_path):
    p = Pager(str(tmp_path / "test.db"))
    yield p
    p.close()


@pytest.fixture
def tree(pager):
    return BTree.create(pager)


def check_invariants(tree: BTree) -> list:
    """Walks the whole tree and returns a list of every key found via a raw
    structural walk (not tree.scan()), while asserting, at every internal
    node, that each child's actual key range matches what that node's
    routing cells claim - this is what actually proves the B-tree's
    internal structure is correct, not just "search happened to work"."""
    keys = []

    def walk(page_id, lower_bound, upper_bound):
        page = tree.pager.get_page(page_id)
        if page.is_leaf():
            for i in range(page.cell_count):
                key = page.get_key(i)
                assert lower_bound <= key, f"key {key} on page {page_id} violates lower bound {lower_bound}"
                if upper_bound is not None:
                    assert key < upper_bound, f"key {key} on page {page_id} violates upper bound {upper_bound}"
                keys.append(key)
            return

        prev_bound = lower_bound
        for i in range(page.cell_count):
            separator, child_id = decode_internal_cell(page.get_cell(i))
            walk(child_id, prev_bound, separator)
            prev_bound = separator
        walk(page.extra, prev_bound, upper_bound)

    walk(tree.root_page_id, 0, None)
    return keys


def test_single_insert_and_get(tree):
    tree.insert(1, b"hello")
    assert tree.get(1) == b"hello"
    assert tree.get(2) is None


def test_insert_many_keys_in_random_order_all_findable(tree):
    keys = list(range(1000))
    random.Random(42).shuffle(keys)
    for k in keys:
        tree.insert(k, f"value-{k}".encode())

    for k in range(1000):
        assert tree.get(k) == f"value-{k}".encode()


def test_insert_forces_a_real_split(tree):
    # Payload sized so a page can hold only a handful of cells - guarantees
    # we actually exercise leaf splitting, not just a single unsplit page.
    payload = b"x" * 300
    for i in range(50):
        tree.insert(i, payload)

    page_ids = tree.page_ids()
    assert len(page_ids) > 1, "expected at least one split to have happened"


def test_scan_returns_keys_in_ascending_order_after_random_inserts(tree):
    keys = list(range(500))
    random.Random(7).shuffle(keys)
    for k in keys:
        tree.insert(k, b"v")

    scanned_keys = [k for k, _ in tree.scan()]
    assert scanned_keys == sorted(keys)


def test_invariants_hold_after_large_randomized_insert_workload(tree):
    keys = list(range(5000))
    random.Random(1).shuffle(keys)
    for k in keys:
        tree.insert(k, f"row-{k}".encode())

    found_keys = check_invariants(tree)
    assert sorted(found_keys) == list(range(5000))


def test_invariants_hold_after_interleaved_insert_and_delete(tree):
    rng = random.Random(99)
    present = set()
    for i in range(3000):
        tree.insert(i, f"row-{i}".encode())
        present.add(i)

    to_delete = rng.sample(sorted(present), 1200)
    for k in to_delete:
        assert tree.delete(k) is True
        present.discard(k)

    found_keys = check_invariants(tree)
    assert sorted(found_keys) == sorted(present)

    for k in present:
        assert tree.get(k) == f"row-{k}".encode()
    for k in to_delete:
        assert tree.get(k) is None


def test_delete_nonexistent_key_returns_false(tree):
    tree.insert(1, b"a")
    assert tree.delete(999) is False
    assert tree.get(1) == b"a"


def test_update_existing_key_changes_payload(tree):
    tree.insert(1, b"short")
    assert tree.update(1, b"a much longer replacement value") is True
    assert tree.get(1) == b"a much longer replacement value"


def test_update_nonexistent_key_returns_false(tree):
    assert tree.update(42, b"x") is False


def test_update_that_forces_a_split_still_finds_all_keys(tree):
    payload = b"x" * 200
    for i in range(30):
        tree.insert(i, payload)
    # Grow one row's payload enough to force it out of its current page.
    tree.update(15, b"y" * 3000)

    assert tree.get(15) == b"y" * 3000
    for i in range(30):
        if i != 15:
            assert tree.get(i) == payload


def test_insert_duplicate_key_raises(tree):
    tree.insert(1, b"a")
    with pytest.raises(KeyError):
        tree.insert(1, b"b")


def test_persistence_across_reopen(tmp_path):
    db_path = str(tmp_path / "persist.db")

    pager1 = Pager(db_path)
    tree1 = BTree.create(pager1)
    for i in range(200):
        tree1.insert(i, f"row-{i}".encode())
    root_id = tree1.root_page_id
    pager1.close()

    pager2 = Pager(db_path)
    tree2 = BTree(pager2, root_id)
    for i in range(200):
        assert tree2.get(i) == f"row-{i}".encode()
    pager2.close()
