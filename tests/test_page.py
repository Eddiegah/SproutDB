import pytest

from sproutdb.page import (
    LEAF,
    INTERNAL,
    Page,
    PageFullError,
    decode_internal_cell,
    decode_leaf_cell,
    encode_internal_cell,
    encode_leaf_cell,
)


def test_new_leaf_page_starts_empty():
    page = Page.new(LEAF)
    assert page.cell_count == 0
    assert page.is_leaf()
    assert page.free_space > 0


def test_insert_and_read_back_leaf_cells_in_sorted_order():
    page = Page.new(LEAF)
    page.insert_cell_at(0, encode_leaf_cell(5, b"five"))
    page.insert_cell_at(0, encode_leaf_cell(1, b"one"))  # inserted before 5
    page.insert_cell_at(1, encode_leaf_cell(3, b"three"))  # inserted between

    assert page.cell_count == 3
    assert [page.get_key(i) for i in range(3)] == [1, 3, 5]
    assert decode_leaf_cell(page.get_cell(1)) == (3, b"three")


def test_delete_cell_removes_it_and_keeps_others():
    page = Page.new(LEAF)
    for key, val in [(1, b"a"), (2, b"b"), (3, b"c")]:
        page.insert_cell_at(page.cell_count, encode_leaf_cell(key, val))

    page.delete_cell_at(1)  # remove key=2

    assert page.cell_count == 2
    assert [decode_leaf_cell(page.get_cell(i)) for i in range(2)] == [(1, b"a"), (3, b"c")]


def test_replace_cell_updates_payload():
    page = Page.new(LEAF)
    page.insert_cell_at(0, encode_leaf_cell(1, b"old"))

    page.replace_cell_at(0, encode_leaf_cell(1, b"much longer new value"))

    assert decode_leaf_cell(page.get_cell(0)) == (1, b"much longer new value")


def test_repeated_insert_delete_does_not_corrupt_free_space_accounting():
    """Regression guard: without compaction on delete, free space could
    appear to shrink forever even though cells are being removed."""
    page = Page.new(LEAF)
    payload = b"x" * 100
    for i in range(20):
        page.insert_cell_at(page.cell_count, encode_leaf_cell(i, payload))
    for _ in range(10):
        page.delete_cell_at(0)

    assert page.cell_count == 10
    # Free space should reflect exactly 10 cells' worth of reclaimed space -
    # each cell costs payload + 8 (key) + 2 (payload_len) + 2 (slot entry) -
    # not be stuck as if nothing was ever deleted.
    empty_page = Page.new(LEAF)
    per_cell_cost = len(payload) + 8 + 2 + 2
    assert page.free_space == empty_page.free_space - (10 * per_cell_cost)


def test_insert_raises_page_full_when_it_genuinely_does_not_fit():
    page = Page.new(LEAF)
    payload = b"x" * 500
    with pytest.raises(PageFullError):
        for i in range(20):  # 20 * ~512 bytes > 4096-byte page
            page.insert_cell_at(page.cell_count, encode_leaf_cell(i, payload))


def test_internal_cell_encode_decode_round_trip():
    cell = encode_internal_cell(key=42, child_page_id=7)
    assert decode_internal_cell(cell) == (42, 7)


def test_internal_page_rightmost_child_via_extra():
    page = Page.new(INTERNAL)
    page.extra = 99
    assert page.extra == 99
    page.insert_cell_at(0, encode_internal_cell(10, 1))
    assert page.extra == 99  # inserting a cell must not disturb `extra`
