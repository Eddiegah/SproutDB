"""Owns the single on-disk file: page allocation and read/write access.

Page 0 is a small fixed-format header page (not a slotted page - it doesn't
need to be, it only ever holds a few fields):

    bytes 0-7:   magic b"SPROUTDB"
    bytes 8-11:  page_count (uint32) - total pages in the file, including this one
    bytes 12-15: catalog_root_page_id (uint32) - root page of the catalog
                 table's own B-tree (see catalog.py)

Writes are write-through (no dirty-page buffering): simpler and still
correct, at some performance cost we're happy to pay for v1. There is no
free-list / page reuse - a deleted row's page space is reclaimed within the
page (see page.py's compaction), but a page that ends up completely empty
is simply left in place rather than being recycled. That's a known,
documented v1 simplification, not an oversight.
"""

from __future__ import annotations

import os
import struct

from sproutdb.page import PAGE_SIZE, Page

MAGIC = b"SPROUTDB"
_HEADER_STRUCT = struct.Struct(">8sII")


class CorruptDatabaseError(Exception):
    pass


class Pager:
    def __init__(self, filename: str):
        self.filename = filename
        is_new = not os.path.exists(filename) or os.path.getsize(filename) == 0
        self._file = open(filename, "r+b" if not is_new else "w+b")
        self._cache: dict[int, Page] = {}

        if is_new:
            self._page_count = 1  # page 0 = header page
            self._catalog_root = 0  # set once catalog.py allocates its root page
            self._write_header()
        else:
            self._read_header()

    # --- header -------------------------------------------------------------

    def _read_header(self) -> None:
        self._file.seek(0)
        raw = self._file.read(PAGE_SIZE)
        if len(raw) < _HEADER_STRUCT.size:
            raise CorruptDatabaseError(f"{self.filename} is too small to be a SproutDB file")
        magic, page_count, catalog_root = _HEADER_STRUCT.unpack_from(raw, 0)
        if magic != MAGIC:
            raise CorruptDatabaseError(f"{self.filename} is not a SproutDB file")
        self._page_count = page_count
        self._catalog_root = catalog_root

    def _write_header(self) -> None:
        buf = bytearray(PAGE_SIZE)
        _HEADER_STRUCT.pack_into(buf, 0, MAGIC, self._page_count, self._catalog_root)
        self._file.seek(0)
        self._file.write(buf)
        self._file.flush()

    @property
    def page_count(self) -> int:
        return self._page_count

    @property
    def catalog_root(self) -> int:
        return self._catalog_root

    @catalog_root.setter
    def catalog_root(self, page_id: int) -> None:
        self._catalog_root = page_id
        self._write_header()

    # --- page access --------------------------------------------------------

    def get_page(self, page_id: int) -> Page:
        if page_id in self._cache:
            return self._cache[page_id]
        self._file.seek(page_id * PAGE_SIZE)
        raw = self._file.read(PAGE_SIZE)
        if len(raw) != PAGE_SIZE:
            raise CorruptDatabaseError(f"page {page_id} is truncated")
        page = Page(bytearray(raw))
        self._cache[page_id] = page
        return page

    def write_page(self, page_id: int, page: Page) -> None:
        self._cache[page_id] = page
        self._file.seek(page_id * PAGE_SIZE)
        self._file.write(page.buf)
        self._file.flush()

    def allocate_page(self, page_type: int) -> tuple[int, Page]:
        page_id = self._page_count
        page = Page.new(page_type)
        self._page_count += 1
        self.write_page(page_id, page)
        self._write_header()
        return page_id, page

    def close(self) -> None:
        self._file.flush()
        self._file.close()
