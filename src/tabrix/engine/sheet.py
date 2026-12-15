"""Cell and Sheet data structures (no UI or calculation logic here)."""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import Any, Iterator, Optional

from .address import CellRange
from .style import DEFAULT_STYLE, CellStyle

DEFAULT_COL_WIDTH = 64   # pixels at 100% zoom (Excel's 8.43 characters)
DEFAULT_ROW_HEIGHT = 20  # pixels at 100% zoom (15 points)

_sheet_ids = itertools.count(1)


@dataclass
class Cell:
    value: Any = None                 # literal value, or the computed result of a formula
    formula: Optional[str] = None     # "=..." when the cell holds a formula
    style: CellStyle = DEFAULT_STYLE
    note: Optional[str] = None
    cached: Any = None                # last value stored by another application (xlsx import)
    error_detail: Optional[str] = None  # parse error text for invalid formulas

    def copy(self) -> "Cell":
        return Cell(self.value, self.formula, self.style, self.note, self.cached, self.error_detail)

    @property
    def is_empty(self) -> bool:
        return self.formula is None and (self.value is None or self.value == "") and self.style is DEFAULT_STYLE \
            and not self.note

    @property
    def input_text(self) -> str:
        """Text shown in the formula bar / editor."""
        from .formula.values import format_general_number
        if self.formula is not None:
            return self.formula
        v = self.value
        if v is None:
            return ""
        if isinstance(v, bool):
            return "TRUE" if v else "FALSE"
        if isinstance(v, float):
            return format_general_number(v)
        return str(v)


@dataclass
class Sheet:
    name: str
    cells: dict[tuple[int, int], Cell] = field(default_factory=dict)
    col_widths: dict[int, int] = field(default_factory=dict)
    row_heights: dict[int, int] = field(default_factory=dict)
    hidden_rows: set[int] = field(default_factory=set)
    hidden_cols: set[int] = field(default_factory=set)
    show_gridlines: bool = True
    tab_color: Optional[str] = None
    autofilter: Optional[CellRange] = None
    filter_criteria: dict[int, set] = field(default_factory=dict)  # column -> allowed display values
    merged: list[CellRange] = field(default_factory=list)  # preserved from files; rendering is pending
    charts: list = field(default_factory=list)             # list[tabrix.engine.chart.Chart]
    id: int = field(default_factory=lambda: next(_sheet_ids))

    # ------------------------------------------------------------------ cells
    def get(self, r: int, c: int) -> Optional[Cell]:
        return self.cells.get((r, c))

    def value(self, r: int, c: int) -> Any:
        cell = self.cells.get((r, c))
        return None if cell is None else cell.value

    def put(self, r: int, c: int, cell: Optional[Cell]) -> None:
        if cell is None or cell.is_empty:
            self.cells.pop((r, c), None)
        else:
            self.cells[(r, c)] = cell

    def iter_range(self, rng: CellRange) -> Iterator[tuple[int, int, Cell]]:
        """Existing cells inside ``rng`` in row-major order (efficient for huge ranges)."""
        if rng.area <= len(self.cells):
            for r in range(rng.r1, rng.r2 + 1):
                for c in range(rng.c1, rng.c2 + 1):
                    cell = self.cells.get((r, c))
                    if cell is not None:
                        yield r, c, cell
        else:
            hits = [(r, c, cell) for (r, c), cell in self.cells.items() if rng.contains(r, c)]
            hits.sort(key=lambda t: (t[0], t[1]))
            yield from hits

    def used_bounds(self) -> tuple[int, int]:
        """(max_row, max_col) of non-empty cells, or (-1, -1) for an empty sheet."""
        if not self.cells:
            return -1, -1
        return max(r for r, _ in self.cells), max(c for _, c in self.cells)

    def used_range(self) -> Optional[CellRange]:
        if not self.cells:
            return None
        rows = [r for r, _ in self.cells]
        cols = [c for _, c in self.cells]
        return CellRange(min(rows), min(cols), max(rows), max(cols))

    # ------------------------------------------------------------------ geometry
    def col_width(self, c: int) -> int:
        if c in self.hidden_cols:
            return 0
        return self.col_widths.get(c, DEFAULT_COL_WIDTH)

    def row_height(self, r: int) -> int:
        if r in self.hidden_rows:
            return 0
        return self.row_heights.get(r, DEFAULT_ROW_HEIGHT)
