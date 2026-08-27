"""Throwaway debug script: insert keys one at a time and run the invariant
checker after EVERY insert to find the exact insert that first breaks
the tree, instead of guessing from a 5000-key failure."""

import random
import sys

from sproutdb.btree import BTree
from sproutdb.page import decode_internal_cell
from sproutdb.pager import Pager


def check_invariants(tree):
    keys = []

    def walk(page_id, lower_bound, upper_bound):
        page = tree.pager.get_page(page_id)
        if page.is_leaf():
            for i in range(page.cell_count):
                key = page.get_key(i)
                if not (lower_bound <= key):
                    raise AssertionError(f"key {key} on page {page_id} violates lower bound {lower_bound}")
                if upper_bound is not None and not (key < upper_bound):
                    raise AssertionError(f"key {key} on page {page_id} violates upper bound {upper_bound}")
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


def dump_tree(tree):
    def walk(page_id, depth):
        page = tree.pager.get_page(page_id)
        indent = "  " * depth
        if page.is_leaf():
            keys = [page.get_key(i) for i in range(page.cell_count)]
            print(f"{indent}LEAF page={page_id} keys={keys} next={page.extra}")
        else:
            cells = [decode_internal_cell(page.get_cell(i)) for i in range(page.cell_count)]
            print(f"{indent}INTERNAL page={page_id} cells={cells} rightmost={page.extra}")
            for _, child in cells:
                walk(child, depth + 1)
            walk(page.extra, depth + 1)

    walk(tree.root_page_id, 0)


keys = list(range(1000))
random.Random(42).shuffle(keys)

pager = Pager("debug.db")
tree = BTree.create(pager)

for n, k in enumerate(keys):
    tree.insert(k, f"value-{k}".encode())
    try:
        check_invariants(tree)
    except AssertionError as e:
        print(f"FAILED after inserting key {k} (insert #{n})")
        print(f"Error: {e}")
        print(f"Keys inserted so far: {sorted(keys[:n+1])}")
        print("\nTree structure:")
        dump_tree(tree)
        sys.exit(1)

print("All good, no invariant violations across", len(keys), "inserts")
