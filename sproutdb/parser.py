"""Recursive-descent parser: tokens -> AST, for SproutDB's SQL subset.

Supported grammar (informally):
    CREATE TABLE name (col TYPE, col TYPE, ...)
    INSERT INTO name [(col, ...)] VALUES (v, ...) [, (v, ...)]*
    SELECT (* | col, ...) FROM name [WHERE cond [AND cond]*] [ORDER BY col [ASC|DESC]] [LIMIT n]
    UPDATE name SET col = v [, col = v]* [WHERE cond [AND cond]*]
    DELETE FROM name [WHERE cond [AND cond]*]

where `cond` is `column OP value` and OP is one of = != <> < > <= >=.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sproutdb.lexer import Token, tokenize


class ParseError(Exception):
    pass


@dataclass
class Condition:
    column: str
    op: str
    value: object


@dataclass
class CreateTable:
    table: str
    columns: list[tuple[str, str]]


@dataclass
class Insert:
    table: str
    columns: list[str] | None
    rows: list[list]


@dataclass
class Select:
    table: str
    columns: list[str] | None  # None = SELECT *
    where: list[Condition] = field(default_factory=list)
    order_by: tuple[str, str] | None = None  # (column, "ASC"|"DESC")
    limit: int | None = None


@dataclass
class Update:
    table: str
    assignments: list[tuple[str, object]]
    where: list[Condition] = field(default_factory=list)


@dataclass
class Delete:
    table: str
    where: list[Condition] = field(default_factory=list)


class Parser:
    def __init__(self, tokens: list[Token]):
        self.tokens = tokens
        self.pos = 0

    def _peek(self) -> Token:
        return self.tokens[self.pos]

    def _advance(self) -> Token:
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def _expect(self, type_: str) -> Token:
        tok = self._peek()
        if tok.type != type_:
            raise ParseError(f"expected {type_} but got {tok.type} ({tok.value!r}) at position {tok.pos}")
        return self._advance()

    def parse(self):
        tok = self._peek()
        if tok.type == "CREATE":
            stmt = self._parse_create_table()
        elif tok.type == "INSERT":
            stmt = self._parse_insert()
        elif tok.type == "SELECT":
            stmt = self._parse_select()
        elif tok.type == "UPDATE":
            stmt = self._parse_update()
        elif tok.type == "DELETE":
            stmt = self._parse_delete()
        else:
            raise ParseError(f"unexpected token {tok.type} at position {tok.pos}")

        if self._peek().type == "SEMI":
            self._advance()
        self._expect("EOF")
        return stmt

    # --- CREATE TABLE -------------------------------------------------------

    def _parse_create_table(self) -> CreateTable:
        self._expect("CREATE")
        self._expect("TABLE")
        table = self._expect("IDENT").value
        self._expect("LPAREN")

        columns = []
        while True:
            name = self._expect("IDENT").value
            type_tok = self._advance()
            if type_tok.type not in ("INTEGER", "TEXT", "REAL"):
                raise ParseError(f"unknown column type {type_tok.value!r} at position {type_tok.pos}")
            columns.append((name, type_tok.type))
            # Tolerate (and ignore) a trailing "PRIMARY KEY" on a column -
            # every table already has an implicit rowid primary key.
            if self._peek().type == "PRIMARY":
                self._advance()
                self._expect("KEY")
            if self._peek().type == "COMMA":
                self._advance()
                continue
            break

        self._expect("RPAREN")
        return CreateTable(table, columns)

    # --- INSERT -----------------------------------------------------------------

    def _parse_insert(self) -> Insert:
        self._expect("INSERT")
        self._expect("INTO")
        table = self._expect("IDENT").value

        columns = None
        if self._peek().type == "LPAREN":
            self._advance()
            columns = [self._expect("IDENT").value]
            while self._peek().type == "COMMA":
                self._advance()
                columns.append(self._expect("IDENT").value)
            self._expect("RPAREN")

        self._expect("VALUES")
        rows = [self._parse_value_tuple()]
        while self._peek().type == "COMMA":
            self._advance()
            rows.append(self._parse_value_tuple())

        return Insert(table, columns, rows)

    def _parse_value_tuple(self) -> list:
        self._expect("LPAREN")
        values = [self._parse_literal()]
        while self._peek().type == "COMMA":
            self._advance()
            values.append(self._parse_literal())
        self._expect("RPAREN")
        return values

    def _parse_literal(self):
        tok = self._peek()
        if tok.type in ("NUMBER", "STRING"):
            return self._advance().value
        if tok.type == "NULL":
            self._advance()
            return None
        raise ParseError(f"expected a literal value at position {tok.pos}, got {tok.type}")

    # --- SELECT -------------------------------------------------------------------

    def _parse_select(self) -> Select:
        self._expect("SELECT")
        if self._peek().type == "STAR":
            self._advance()
            columns = None
        else:
            columns = [self._expect("IDENT").value]
            while self._peek().type == "COMMA":
                self._advance()
                columns.append(self._expect("IDENT").value)

        self._expect("FROM")
        table = self._expect("IDENT").value

        where = self._parse_optional_where()

        order_by = None
        if self._peek().type == "ORDER":
            self._advance()
            self._expect("BY")
            col = self._expect("IDENT").value
            direction = "ASC"
            if self._peek().type in ("ASC", "DESC"):
                direction = self._advance().type
            order_by = (col, direction)

        limit = None
        if self._peek().type == "LIMIT":
            self._advance()
            limit = self._expect("NUMBER").value

        return Select(table, columns, where, order_by, limit)

    # --- UPDATE / DELETE ---------------------------------------------------------

    def _parse_update(self) -> Update:
        self._expect("UPDATE")
        table = self._expect("IDENT").value
        self._expect("SET")

        assignments = [self._parse_assignment()]
        while self._peek().type == "COMMA":
            self._advance()
            assignments.append(self._parse_assignment())

        where = self._parse_optional_where()
        return Update(table, assignments, where)

    def _parse_assignment(self) -> tuple[str, object]:
        col = self._expect("IDENT").value
        self._expect("OP")  # must be "="
        return col, self._parse_literal()

    def _parse_delete(self) -> Delete:
        self._expect("DELETE")
        self._expect("FROM")
        table = self._expect("IDENT").value
        where = self._parse_optional_where()
        return Delete(table, where)

    # --- shared: WHERE --------------------------------------------------------------

    def _parse_optional_where(self) -> list[Condition]:
        if self._peek().type != "WHERE":
            return []
        self._advance()
        conditions = [self._parse_condition()]
        while self._peek().type == "AND":
            self._advance()
            conditions.append(self._parse_condition())
        return conditions

    def _parse_condition(self) -> Condition:
        column = self._expect("IDENT").value
        op = self._expect("OP").value
        value = self._parse_literal()
        return Condition(column, op, value)


def parse(sql: str):
    return Parser(tokenize(sql)).parse()
