"""Row <-> bytes encoding. Each column value is encoded as a type tag byte
followed by its value bytes, concatenated in schema-column order. Simple
and not space-optimal (no varints), but easy to get right, which matters
more here than shaving bytes.
"""

from __future__ import annotations

import struct

NULL = 0
INTEGER = 1
TEXT = 2
REAL = 3

TYPE_NAMES = {"INTEGER": INTEGER, "TEXT": TEXT, "REAL": REAL}


def encode_row(values: list, column_types: list[int]) -> bytes:
    if len(values) != len(column_types):
        raise ValueError(f"expected {len(column_types)} values, got {len(values)}")
    out = bytearray()
    for value, col_type in zip(values, column_types):
        if value is None:
            out.append(NULL)
            continue
        if col_type == INTEGER:
            out.append(INTEGER)
            out += struct.pack(">q", int(value))
        elif col_type == REAL:
            out.append(REAL)
            out += struct.pack(">d", float(value))
        elif col_type == TEXT:
            encoded = str(value).encode("utf-8")
            out.append(TEXT)
            out += struct.pack(">I", len(encoded))
            out += encoded
        else:
            raise ValueError(f"unknown column type {col_type}")
    return bytes(out)


def decode_row(data: bytes, column_count: int) -> list:
    values = []
    offset = 0
    for _ in range(column_count):
        tag = data[offset]
        offset += 1
        if tag == NULL:
            values.append(None)
        elif tag == INTEGER:
            (v,) = struct.unpack_from(">q", data, offset)
            values.append(v)
            offset += 8
        elif tag == REAL:
            (v,) = struct.unpack_from(">d", data, offset)
            values.append(v)
            offset += 8
        elif tag == TEXT:
            (length,) = struct.unpack_from(">I", data, offset)
            offset += 4
            values.append(data[offset : offset + length].decode("utf-8"))
            offset += length
        else:
            raise ValueError(f"corrupt row data: unknown type tag {tag}")
    return values
