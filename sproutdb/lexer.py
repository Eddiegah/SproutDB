"""Tokenizer for SproutDB's small SQL subset."""

from __future__ import annotations

from dataclasses import dataclass

KEYWORDS = {
    "CREATE", "TABLE", "INSERT", "INTO", "VALUES", "SELECT", "FROM", "WHERE",
    "UPDATE", "SET", "DELETE", "AND", "ORDER", "BY", "ASC", "DESC", "LIMIT",
    "NULL", "INTEGER", "TEXT", "REAL", "PRIMARY", "KEY",
}  # fmt: skip

_SINGLE_CHAR_OPS = {"(": "LPAREN", ")": "RPAREN", ",": "COMMA", ";": "SEMI", "*": "STAR"}


@dataclass
class Token:
    type: str
    value: object
    pos: int


class LexError(Exception):
    pass


def tokenize(sql: str) -> list[Token]:
    tokens = []
    i, n = 0, len(sql)

    while i < n:
        c = sql[i]

        if c.isspace():
            i += 1
            continue

        if c in _SINGLE_CHAR_OPS:
            tokens.append(Token(_SINGLE_CHAR_OPS[c], c, i))
            i += 1
            continue

        if c in "=<>!":
            start = i
            i += 1
            if i < n and sql[i] == "=":
                i += 1
            op = sql[start:i]
            if op not in ("=", "<", ">", "<=", ">=", "<>", "!="):
                raise LexError(f"unexpected character {op!r} at position {start}")
            tokens.append(Token("OP", op, start))
            continue

        if c == "'":
            start = i
            i += 1
            buf = []
            while i < n and sql[i] != "'":
                buf.append(sql[i])
                i += 1
            if i >= n:
                raise LexError(f"unterminated string literal starting at position {start}")
            i += 1  # closing quote
            tokens.append(Token("STRING", "".join(buf), start))
            continue

        if c.isdigit() or (c == "-" and i + 1 < n and sql[i + 1].isdigit()):
            start = i
            i += 1
            is_float = False
            while i < n and (sql[i].isdigit() or sql[i] == "."):
                if sql[i] == ".":
                    is_float = True
                i += 1
            text = sql[start:i]
            tokens.append(Token("NUMBER", float(text) if is_float else int(text), start))
            continue

        if c.isalpha() or c == "_":
            start = i
            i += 1
            while i < n and (sql[i].isalnum() or sql[i] == "_"):
                i += 1
            word = sql[start:i]
            upper = word.upper()
            if upper in KEYWORDS:
                tokens.append(Token(upper, word, start))
            else:
                tokens.append(Token("IDENT", word, start))
            continue

        raise LexError(f"unexpected character {c!r} at position {i}")

    tokens.append(Token("EOF", None, n))
    return tokens
