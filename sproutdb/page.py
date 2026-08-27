"""Slotted-page layout: the on-disk format every page (leaf or internal) uses.

Layout of a PAGE_SIZE-byte page:

    [ header (12 bytes) ][ slot array (2 bytes * cell_count) ][ free space ][ cells ]
    0                    12                                  free_start    free_end   PAGE_SIZE

The slot array holds, for each cell in sorted-by-key order, the byte offset
(within the page) where that cell's bytes begin. Cells themselves are packed
from the END of the page backward, so variable-length cells (rows with TEXT
columns) don't waste space the way fixed-size records would - this is the
same "slotted page" technique SQLite and Postgres use.

Header (12 bytes):
    byte 0:    page_type (1 = leaf, 2 = internal)
    byte 1:    reserved
    bytes 2-3: cell_count (uint16)
    bytes 4-5: free_start (uint16) - end of the slot array / start of free space
    bytes 6-7: free_end (uint16) - start of the cell area / end of free space
    bytes 8-11: extra (uint32) - leaf: next-leaf-page-id (0 = none, for range
                scans without re-walking from the root); internal:
                rightmost-child-page-id (see btree.py for the routing
                convention)

Cell formats are self-describing (a page never needs outside help to know a
cell's length), which is what lets insert/delete/compact live entirely here:
    leaf cell:     [key: uint64][payload_len: uint16][payload: bytes]
    internal cell: [key: uint64][child_page_id: uint32]              (fixed, 12 bytes)
"""

from __future__ import annotations

import struct

PAGE_SIZE = 4096
HEADER_SIZE = 12
INTERNAL_CELL_SIZE = 12  # key(8) + child_page_id(4)

LEAF = 1
INTERNAL = 2

_HEADER_STRUCT = struct.Struct(">BBHHHI")  # type, reserved, cell_count, free_start, free_end, extra
_SLOT_STRUCT = struct.Struct(">H")
_LEAF_CELL_PREFIX = struct.Struct(">QH")  # key, payload_len


def encode_leaf_cell(key: int, payload: bytes) -> bytes:
    return _LEAF_CELL_PREFIX.pack(key, len(payload)) + payload


def decode_leaf_cell(cell: bytes) -> tuple[int, bytes]:
    key, payload_len = _LEAF_CELL_PREFIX.unpack_from(cell, 0)
    return key, bytes(cell[_LEAF_CELL_PREFIX.size : _LEAF_CELL_PREFIX.size + payload_len])


_INTERNAL_CELL_STRUCT = struct.Struct(">QI")  # key, child_page_id


def encode_internal_cell(key: int, child_page_id: int) -> bytes:
    return _INTERNAL_CELL_STRUCT.pack(key, child_page_id)


def decode_internal_cell(cell: bytes) -> tuple[int, int]:
    return _INTERNAL_CELL_STRUCT.unpack(cell)


class PageFullError(Exception):
    """Raised when a cell won't fit even after compaction - caller must split."""


class Page:
    def __init__(self, buf: bytearray):
        assert len(buf) == PAGE_SIZE
        self.buf = buf

    @classmethod
    def new(cls, page_type: int) -> "Page":
        buf = bytearray(PAGE_SIZE)
        page = cls(buf)
        page._write_header(page_type, 0, HEADER_SIZE, PAGE_SIZE, 0)
        return page

    # --- header accessors ---------------------------------------------------

    def _read_header(self):
        return _HEADER_STRUCT.unpack_from(self.buf, 0)

    def _write_header(self, page_type, cell_count, free_start, free_end, extra):
        _HEADER_STRUCT.pack_into(self.buf, 0, page_type, 0, cell_count, free_start, free_end, extra)

    @property
    def page_type(self) -> int:
        return self.buf[0]

    @property
    def cell_count(self) -> int:
        return self._read_header()[2]

    @property
    def free_start(self) -> int:
        return self._read_header()[3]

    @property
    def free_end(self) -> int:
        return self._read_header()[4]

    @property
    def extra(self) -> int:
        return self._read_header()[5]

    @extra.setter
    def extra(self, value: int) -> None:
        _, _, cell_count, free_start, free_end, _ = self._read_header()
        self._write_header(self.page_type, cell_count, free_start, free_end, value)

    @property
    def free_space(self) -> int:
        return self.free_end - self.free_start

    def is_leaf(self) -> bool:
        return self.page_type == LEAF

    # --- cell access ----------------------------------------------------------

    def _slot_offset(self, index: int) -> int:
        return HEADER_SIZE + index * 2

    def _cell_start(self, index: int) -> int:
        (off,) = _SLOT_STRUCT.unpack_from(self.buf, self._slot_offset(index))
        return off

    def _cell_length_at(self, start: int) -> int:
        if self.is_leaf():
            _, payload_len = _LEAF_CELL_PREFIX.unpack_from(self.buf, start)
            return _LEAF_CELL_PREFIX.size + payload_len
        return INTERNAL_CELL_SIZE

    def get_cell(self, index: int) -> bytes:
        start = self._cell_start(index)
        length = self._cell_length_at(start)
        return bytes(self.buf[start : start + length])

    def get_key(self, index: int) -> int:
        """First 8 bytes of any cell are always the key - fast path that
        avoids decoding the whole cell, used heavily during B-tree search."""
        start = self._cell_start(index)
        return struct.unpack_from(">Q", self.buf, start)[0]

    # --- mutation ---------------------------------------------------------------

    def _all_cells(self) -> list[bytes]:
        return [self.get_cell(i) for i in range(self.cell_count)]

    def _compact(self, cells: list[bytes]) -> None:
        """Repack `cells` (already in final slot order) tightly against the
        end of the page, eliminating fragmentation from prior deletes."""
        write_at = PAGE_SIZE
        offsets = []
        for cell in reversed(cells):
            write_at -= len(cell)
            self.buf[write_at : write_at + len(cell)] = cell
            offsets.append(write_at)
        offsets.reverse()
        for i, off in enumerate(offsets):
            _SLOT_STRUCT.pack_into(self.buf, self._slot_offset(i), off)
        free_start = HEADER_SIZE + len(cells) * 2
        self._write_header(self.page_type, len(cells), free_start, write_at, self.extra)

    def insert_cell_at(self, index: int, cell: bytes) -> None:
        """Insert `cell` so it becomes the cell at sorted position `index`.
        Raises PageFullError if it doesn't fit even after compacting - the
        caller (btree.py) is responsible for splitting the page and retrying."""
        needed = 2 + len(cell)
        if needed > self.free_space:
            self._compact(self._all_cells())
            if needed > self.free_space:
                raise PageFullError(f"cell of {len(cell)} bytes doesn't fit")

        cells = self._all_cells()
        cells.insert(index, cell)
        self._compact(cells)

    def delete_cell_at(self, index: int) -> None:
        cells = self._all_cells()
        del cells[index]
        self._compact(cells)

    def replace_cell_at(self, index: int, cell: bytes) -> None:
        """Used for UPDATE (leaf) and for rewriting a routing key (internal)."""
        cells = self._all_cells()
        cells[index] = cell
        needed = HEADER_SIZE + len(cells) * 2 + sum(len(c) for c in cells)
        if needed > PAGE_SIZE:
            raise PageFullError(f"replacement cell of {len(cell)} bytes doesn't fit")
        self._compact(cells)
