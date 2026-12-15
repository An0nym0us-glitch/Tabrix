"""Chart model (no UI): what a chart shows and where it sits on its sheet.

A chart reads its data from a rectangular range on the sheet it lives on.
Charts are immutable values; edits replace them through the Document so they
are undoable.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field, replace
from typing import Any, Optional

from .address import CellRange
from .numfmt import format_value

CHART_TYPES = {
    "column": "Clustered Column",
    "bar": "Clustered Bar",
    "line": "Line",
    "area": "Area",
    "pie": "Pie",
    "scatter": "Scatter",
}

_chart_ids = itertools.count(1)


@dataclass(frozen=True)
class Chart:
    kind: str
    source: CellRange
    title: str = ""
    anchor: tuple[int, int] = (0, 0)   # top-left cell (row, col)
    width: int = 480                   # pixels at 100% zoom
    height: int = 288
    show_legend: bool = True
    series_in_rows: bool = False
    id: int = field(default_factory=lambda: next(_chart_ids), compare=False)

    def with_(self, **changes) -> "Chart":
        return replace(self, **changes)


@dataclass
class Series:
    name: str
    values: list[Optional[float]]


@dataclass
class ChartData:
    categories: list[str]
    series: list[Series]
    x_values: Optional[list[Optional[float]]] = None   # scatter: numeric X

    @property
    def empty(self) -> bool:
        return not self.series or all(all(v is None for v in s.values) for s in self.series)


def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return float(v)
    return None


def _text(sheet, r: int, c: int) -> str:
    cell = sheet.get(r, c)
    if cell is None or cell.value is None:
        return ""
    return format_value(cell.value, cell.style.number_format).text


def _grid(sheet, chart: Chart) -> list[list[Any]]:
    rng = chart.source
    grid = [[sheet.value(r, c) for c in range(rng.c1, rng.c2 + 1)] for r in range(rng.r1, rng.r2 + 1)]
    return [list(col) for col in zip(*grid)] if chart.series_in_rows else grid


def _layout(grid: list[list[Any]]) -> tuple[bool, bool]:
    """(has_header_row, has_label_column) in series-major orientation."""
    n_rows, n_cols = len(grid), len(grid[0]) if grid else 0
    if not n_rows or not n_cols:
        return False, False

    def is_text(v):
        return isinstance(v, str) and v != ""
    header = n_rows > 1 and any(is_text(v) for v in grid[0][1 if n_cols > 1 else 0:]) and \
        not any(_num(v) is not None for v in grid[0][1:])
    data_rows = range(1 if header else 0, n_rows)
    label_col = n_cols > 1 and all(_num(grid[i][0]) is None for i in data_rows) and \
        any(grid[i][0] not in (None, "") for i in data_rows)
    return header, label_col


def chart_layout(sheet, chart: Chart) -> tuple[bool, bool]:
    return _layout(_grid(sheet, chart))


def chart_data(sheet, chart: Chart) -> ChartData:
    """Interpret the chart's source range the way Excel's quick charts do.

    A first row whose cells (after the first) are text is used for series
    names; a first column of text is used for category labels. With
    ``series_in_rows`` the roles of rows and columns are swapped.
    """
    rng = chart.source
    grid = _grid(sheet, chart)
    if not grid or not grid[0]:
        return ChartData([], [])
    if chart.series_in_rows:
        to_rc = lambda i, j: (rng.r1 + j, rng.c1 + i)  # noqa: E731
    else:
        to_rc = lambda i, j: (rng.r1 + i, rng.c1 + j)  # noqa: E731
    n_rows, n_cols = len(grid), len(grid[0])
    header, label_col = _layout(grid)
    data_rows = range(1 if header else 0, n_rows)
    if chart.kind == "scatter" and not label_col and n_cols > 1:
        # first column holds numeric X values
        xs = [_num(grid[i][0]) for i in data_rows]
        series = []
        for j in range(1, n_cols):
            name = _text(sheet, *to_rc(0, j)) if header else f"Series{j}"
            series.append(Series(name, [_num(grid[i][j]) for i in data_rows]))
        return ChartData([str(x) for x in xs], series, xs)
    first_series_col = 1 if label_col else 0
    cats = [_text(sheet, *to_rc(i, 0)) if label_col else str(k + 1) for k, i in enumerate(data_rows)]
    series = []
    for j in range(first_series_col, n_cols):
        name = _text(sheet, *to_rc(0, j)) if header else f"Series{j - first_series_col + 1}"
        series.append(Series(name, [_num(grid[i][j]) for i in data_rows]))
    return ChartData(cats, series)


def default_anchor(source: CellRange) -> tuple[int, int]:
    """Place a new chart just right of its data."""
    return source.r1, source.c2 + 2
