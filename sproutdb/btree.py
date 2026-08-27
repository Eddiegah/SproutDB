"""A B+tree over pages managed by a Pager.

Only leaf pages hold data (key -> row payload); internal pages are pure
routing. Leaves are linked via `page.extra` (next-leaf-page-id) so ordered
range scans never have to re-walk from the root.

Internal-node convention: a node with sorted cells [(k0,c0), (k1,c1), ...,
(k(n-1), c(n-1))] plus `extra` = rightmost child r means:
    c0          handles keys <  k0
    c1          handles k0 <= keys <  k1
    ...
    c(n-1)      handles k(n-2) <= keys < k(n-1)
    r           handles keys >= k(n-1)
i.e. each cell's key is the smallest key in the subtree *after* its own
child - the separator that was "pulled up" when that child was split off
from what's now the next entry (or the rightmost).

Known v1 limitation, documented rather than silently missing: delete does
not merge/rebalance underfull nodes. The tree stays fully correct (every
remaining key is still found by search/scan, in order) but can become
sparse after heavy deletion. Real engines (and later versions of this one)
reclaim that space; v1 doesn't.
"""

from __future__ import annotations

from dataclasses import dataclass

from sproutdb.page import (
    HEADER_SIZE,
    INTERNAL,
    INTERNAL_CELL_SIZE,
    LEAF,
    PAGE_SIZE,
    Page,
    PageFullError,
    decode_internal_cell,
    decode_leaf_cell,
    encode_internal_cell,
    encode_leaf_cell,
)
from sproutdb.pager import Pager

_SLOT_SIZE = 2
_MAX_INTERNAL_ENTRIES = (PAGE_SIZE - HEADER_SIZE) // (_SLOT_SIZE + INTERNAL_CELL_SIZE)


@dataclass
class _PathStep:
    page_id: int
    page: Page
    # Index of the cell whose child led to the next step down, or None if
    # it was the `extra`/rightmost pointer. None for the final (leaf) step.
    child_index: int | None


class BTree:
    def __init__(self, pager: Pager, root_page_id: int):
        self.pager = pager
        self.root_page_id = root_page_id

    @classmethod
    def create(cls, pager: Pager) -> "BTree":
        root_id, _ = pager.allocate_page(LEAF)
        return cls(pager, root_id)

    # --- traversal ------------------------------------------------------------

    def _find_path(self, key: int) -> list[_PathStep]:
        """Returns root-to-leaf path. `step.child_index` means "the slot in
        the PREVIOUS step's page that routes down to this step's page" (None
        for the root, which has no parent). This is the index the leaf/node
        being split needs in order to update its OWN slot in its parent -
        not "which of my own children did I pick," which would be the wrong
        piece of information for a node to know about itself."""
        page_id = self.root_page_id
        page = self.pager.get_page(page_id)
        path = [_PathStep(page_id, page, None)]

        while not path[-1].page.is_leaf():
            current = path[-1].page
            child_index = None
            child_id = current.extra
            for i in range(current.cell_count):
                if key < current.get_key(i):
                    child_index = i
                    _, child_id = decode_internal_cell(current.get_cell(i))
                    break
            child_page = self.pager.get_page(child_id)
            path.append(_PathStep(child_id, child_page, child_index))

        return path

    @staticmethod
    def _leaf_insert_index(page: Page, key: int) -> int:
        for i in range(page.cell_count):
            if page.get_key(i) >= key:
                return i
        return page.cell_count

    # --- reads --------------------------------------------------------------------

    def get(self, key: int) -> bytes | None:
        leaf = self._find_path(key)[-1].page
        idx = self._leaf_insert_index(leaf, key)
        if idx < leaf.cell_count and leaf.get_key(idx) == key:
            return decode_leaf_cell(leaf.get_cell(idx))[1]
        return None

    def scan(self):
        """Yields (key, payload) for every row, in ascending key order."""
        page_id = self.root_page_id
        page = self.pager.get_page(page_id)
        while not page.is_leaf():
            page_id = decode_internal_cell(page.get_cell(0))[1] if page.cell_count else page.extra
            page = self.pager.get_page(page_id)

        while page_id != 0:
            page = self.pager.get_page(page_id)
            for i in range(page.cell_count):
                yield decode_leaf_cell(page.get_cell(i))
            page_id = page.extra

    # --- insert -----------------------------------------------------------------

    def insert(self, key: int, payload: bytes) -> None:
        path = self._find_path(key)
        leaf_step = path[-1]
        leaf = leaf_step.page
        idx = self._leaf_insert_index(leaf, key)
        if idx < leaf.cell_count and leaf.get_key(idx) == key:
            raise KeyError(f"duplicate key {key}")

        cell = encode_leaf_cell(key, payload)
        try:
            leaf.insert_cell_at(idx, cell)
            self.pager.write_page(leaf_step.page_id, leaf)
        except PageFullError:
            self._split_leaf(path, idx, cell)

    def update(self, key: int, new_payload: bytes) -> bool:
        path = self._find_path(key)
        leaf_step = path[-1]
        leaf = leaf_step.page
        idx = self._leaf_insert_index(leaf, key)
        if idx >= leaf.cell_count or leaf.get_key(idx) != key:
            return False

        new_cell = encode_leaf_cell(key, new_payload)
        try:
            leaf.replace_cell_at(idx, new_cell)
            self.pager.write_page(leaf_step.page_id, leaf)
        except PageFullError:
            # New payload is too big to fit in place - remove and reinsert
            # (which may trigger a normal split).
            leaf.delete_cell_at(idx)
            self.pager.write_page(leaf_step.page_id, leaf)
            self.insert(key, new_payload)
        return True

    def delete(self, key: int) -> bool:
        path = self._find_path(key)
        leaf_step = path[-1]
        leaf = leaf_step.page
        idx = self._leaf_insert_index(leaf, key)
        if idx >= leaf.cell_count or leaf.get_key(idx) != key:
            return False
        leaf.delete_cell_at(idx)
        self.pager.write_page(leaf_step.page_id, leaf)
        return True

    # --- splitting ------------------------------------------------------------------

    def _split_leaf(self, path: list[_PathStep], idx: int, new_cell: bytes) -> None:
        leaf_step = path[-1]
        old_leaf = leaf_step.page

        all_cells = [old_leaf.get_cell(i) for i in range(old_leaf.cell_count)]
        all_cells.insert(idx, new_cell)
        mid = len(all_cells) // 2
        left_cells, right_cells = all_cells[:mid], all_cells[mid:]

        new_page_id, new_leaf = self.pager.allocate_page(LEAF)
        new_leaf.extra = old_leaf.extra
        for c in right_cells:
            new_leaf.insert_cell_at(new_leaf.cell_count, c)

        rebuilt_left = Page.new(LEAF)
        rebuilt_left.extra = new_page_id
        for c in left_cells:
            rebuilt_left.insert_cell_at(rebuilt_left.cell_count, c)

        self.pager.write_page(leaf_step.page_id, rebuilt_left)
        self.pager.write_page(new_page_id, new_leaf)

        separator_key = decode_leaf_cell(right_cells[0])[0]
        self._insert_into_parent(path[:-1], leaf_step.page_id, leaf_step.child_index, separator_key, new_page_id)

    def _insert_into_parent(
        self,
        parent_path: list[_PathStep],
        left_id: int,
        left_child_index: int | None,
        separator_key: int,
        right_id: int,
    ) -> None:
        if not parent_path:
            new_root_id, new_root = self.pager.allocate_page(INTERNAL)
            new_root.insert_cell_at(0, encode_internal_cell(separator_key, left_id))
            new_root.extra = right_id
            self.pager.write_page(new_root_id, new_root)
            self.root_page_id = new_root_id
            return

        parent_step = parent_path[-1]
        parent = parent_step.page

        # Build the full desired (key, child) routing list for this node -
        # including its current rightmost as a trailing sentinel entry with
        # key=None - then decide whether it fits in one page or must split.
        entries: list[list] = [list(decode_internal_cell(parent.get_cell(i))) for i in range(parent.cell_count)]
        entries.append([None, parent.extra])  # sentinel: rightmost

        if left_child_index is None:
            entries.insert(len(entries) - 1, [separator_key, left_id])
            entries[-1][1] = right_id
        else:
            entries.insert(left_child_index, [separator_key, left_id])
            entries[left_child_index + 1][1] = right_id

        routed = entries[:-1]  # real cells
        new_rightmost = entries[-1][1]

        if len(routed) <= _MAX_INTERNAL_ENTRIES:
            rebuilt = Page.new(INTERNAL)
            rebuilt.extra = new_rightmost
            for k, c in routed:
                rebuilt.insert_cell_at(rebuilt.cell_count, encode_internal_cell(k, c))
            self.pager.write_page(parent_step.page_id, rebuilt)
            return

        self._split_internal(parent_path, routed, new_rightmost)

    def _split_internal(self, path: list[_PathStep], routed: list[list], rightmost: int) -> None:
        node_step = path[-1]
        mid = len(routed) // 2
        separator_key, mid_child = routed[mid]

        left_entries = routed[:mid]
        right_entries = routed[mid + 1 :]

        rebuilt_left = Page.new(INTERNAL)
        rebuilt_left.extra = mid_child
        for k, c in left_entries:
            rebuilt_left.insert_cell_at(rebuilt_left.cell_count, encode_internal_cell(k, c))

        new_page_id, new_right = self.pager.allocate_page(INTERNAL)
        new_right.extra = rightmost
        for k, c in right_entries:
            new_right.insert_cell_at(new_right.cell_count, encode_internal_cell(k, c))

        self.pager.write_page(node_step.page_id, rebuilt_left)
        self.pager.write_page(new_page_id, new_right)

        self._insert_into_parent(path[:-1], node_step.page_id, node_step.child_index, separator_key, new_page_id)

    # --- diagnostics (used by tests and the REPL's .pages command) -----------------

    def page_ids(self) -> set[int]:
        """All page ids reachable from the root - for counting/inspection."""
        seen = set()
        stack = [self.root_page_id]
        while stack:
            pid = stack.pop()
            if pid in seen:
                continue
            seen.add(pid)
            page = self.pager.get_page(pid)
            if not page.is_leaf():
                for i in range(page.cell_count):
                    stack.append(decode_internal_cell(page.get_cell(i))[1])
                stack.append(page.extra)
        return seen
