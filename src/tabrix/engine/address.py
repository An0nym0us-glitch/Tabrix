"""A1-style cell address helpers. Internally rows and columns are 0-based."""
from __future__ import annotations

import re
from dataclasses import dataclass

MAX_ROWS = 1_048_576
MAX_COLS = 16_384

_CELL_RE = re.compile(r"^\$?([A-Za-z]{1,3})\$?([0-9]{1,7})$")


def col_to_letters(col: int) -> str:
    """0 -> 'A', 25 -> 'Z', 26 -> 'AA'."""
    if col < 0:
        raise ValueError("column must be >= 0")
    n = col + 1
    out = []
    while n:
        n, rem = divmod(n - 1, 26)
        out.append(chr(65 + rem))
    return "".join(reversed(out))


def letters_to_col(letters: str) -> int:
    """'A' -> 0, 'AA' -> 26."""
    n = 0
    for ch in letters.upper():
        if not "A" <= ch <= "Z":
            raise ValueError(f"invalid column letters: {letters!r}")
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def cell_name(row: int, col: int) -> str:
    return f"{col_to_letters(col)}{row + 1}"


def parse_cell(ref: str) -> tuple[int, int]:
    """'B3' or '$B$3' -> (2, 1). Raises ValueError for invalid input."""
    m = _CELL_RE.match(ref.strip())
    if not m:
        raise ValueError(f"invalid cell reference: {ref!r}")
    col = letters_to_col(m.group(1))
    row = int(m.group(2)) - 1
    if not (0 <= row < MAX_ROWS and 0 <= col < MAX_COLS):
        raise ValueError(f"cell reference out of bounds: {ref!r}")
    return row, col


@dataclass(frozen=True, order=True)
class CellRange:
    """Inclusive rectangular range."""
    r1: int
    c1: int
    r2: int
    c2: int

    @staticmethod
    def of(r1: int, c1: int, r2: int, c2: int) -> "CellRange":
        return CellRange(min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2))

    @staticmethod
    def single(r: int, c: int) -> "CellRange":
        return CellRange(r, c, r, c)

    @property
    def rows(self) -> int:
        return self.r2 - self.r1 + 1

    @property
    def cols(self) -> int:
        return self.c2 - self.c1 + 1

    @property
    def area(self) -> int:
        return self.rows * self.cols

    def contains(self, r: int, c: int) -> bool:
        return self.r1 <= r <= self.r2 and self.c1 <= c <= self.c2

    def intersects(self, other: "CellRange") -> bool:
        return not (other.r1 > self.r2 or other.r2 < self.r1 or other.c1 > self.c2 or other.c2 < self.c1)

    def intersection(self, other: "CellRange") -> "CellRange | None":
        if not self.intersects(other):
            return None
        return CellRange(max(self.r1, other.r1), max(self.c1, other.c1), min(self.r2, other.r2), min(self.c2, other.c2))

    def cells(self):
        for r in range(self.r1, self.r2 + 1):
            for c in range(self.c1, self.c2 + 1):
                yield r, c

    def to_a1(self) -> str:
        if self.r1 == self.r2 and self.c1 == self.c2:
            return cell_name(self.r1, self.c1)
        if self.r1 == 0 and self.r2 == MAX_ROWS - 1:
            return f"{col_to_letters(self.c1)}:{col_to_letters(self.c2)}"
        if self.c1 == 0 and self.c2 == MAX_COLS - 1:
            return f"{self.r1 + 1}:{self.r2 + 1}"
        return f"{cell_name(self.r1, self.c1)}:{cell_name(self.r2, self.c2)}"


def parse_range(text: str) -> CellRange:
    """Parse 'A1', 'A1:B5', 'A:C' or '2:4' (no sheet prefix)."""
    text = text.strip().replace("$", "")
    if ":" not in text:
        r, c = parse_cell(text)
        return CellRange.single(r, c)
    a, b = text.split(":", 1)
    if a.isalpha() and b.isalpha():
        return CellRange.of(0, letters_to_col(a), MAX_ROWS - 1, letters_to_col(b))
    if a.isdigit() and b.isdigit():
        return CellRange.of(int(a) - 1, 0, int(b) - 1, MAX_COLS - 1)
    r1, c1 = parse_cell(a)
    r2, c2 = parse_cell(b)
    return CellRange.of(r1, c1, r2, c2)


def quote_sheet_name(name: str) -> str:
    """Quote a sheet name for use in a formula reference when needed."""
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", name) and not _CELL_RE.match(name):
        return name
    return "'" + name.replace("'", "''") + "'"
