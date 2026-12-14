"""Sorting and AutoFilter helpers (pure functions over a Sheet)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from .address import CellRange
from .formula.values import ErrorValue
from .numfmt import format_value
from .sheet import Sheet

BLANK_LABEL = "(Blanks)"


@dataclass(frozen=True)
class SortKey:
    col: int               # absolute column index
    ascending: bool = True


def _rank(v: Any) -> tuple:
    """Excel sort order: numbers < text < logical < errors. Blanks handled separately."""
    if isinstance(v, bool):
        return (2, v)
    if isinstance(v, (int, float)):
        return (0, float(v))
    if isinstance(v, ErrorValue):
        return (3, v.code)
    return (1, str(v).lower())


def sorted_row_order(sheet: Sheet, rng: CellRange, keys: list[SortKey]) -> list[int]:
    """Return the source rows of ``rng`` in their new order (blanks always last)."""
    rows = list(range(rng.r1, rng.r2 + 1))
    # stable multi-key sort: apply keys from last to first
    for key in reversed(keys):
        blanks = [r for r in rows if sheet.value(r, key.col) in (None, "")]
        filled = [r for r in rows if sheet.value(r, key.col) not in (None, "")]
        filled.sort(key=lambda r: _rank(sheet.value(r, key.col)), reverse=not key.ascending)
        rows = filled + blanks
    return rows


def current_region(sheet: Sheet, r: int, c: int) -> CellRange:
    """Expand from a cell to the surrounding block of non-empty cells (like Ctrl+A / Ctrl+*)."""
    def filled(rr, cc):
        cell = sheet.get(rr, cc)
        return cell is not None and (cell.value not in (None, "") or cell.formula is not None)

    r1 = r2 = r
    c1 = c2 = c
    changed = True
    while changed:
        changed = False
        if r1 > 0 and any(filled(r1 - 1, cc) for cc in range(max(0, c1 - 1), c2 + 2)):
            r1 -= 1
            changed = True
        if any(filled(r2 + 1, cc) for cc in range(max(0, c1 - 1), c2 + 2)):
            r2 += 1
            changed = True
        if c1 > 0 and any(filled(rr, c1 - 1) for rr in range(max(0, r1 - 1), r2 + 2)):
            c1 -= 1
            changed = True
        if any(filled(rr, c2 + 1) for rr in range(max(0, r1 - 1), r2 + 2)):
            c2 += 1
            changed = True
    return CellRange(r1, c1, r2, c2)


def guess_has_header(sheet: Sheet, rng: CellRange) -> bool:
    """Heuristic used by Excel: first row is text while the row below has numbers."""
    if rng.rows < 2:
        return False
    first = [sheet.value(rng.r1, c) for c in range(rng.c1, rng.c2 + 1)]
    second = [sheet.value(rng.r1 + 1, c) for c in range(rng.c1, rng.c2 + 1)]
    if not all(isinstance(v, str) and v for v in first):
        return False
    header_bold = all((sheet.get(rng.r1, c) is not None and sheet.get(rng.r1, c).style.bold)
                      for c in range(rng.c1, rng.c2 + 1))
    return header_bold or any(v is not None and not isinstance(v, str) for v in second)


def display_text(sheet: Sheet, r: int, c: int) -> str:
    cell = sheet.get(r, c)
    if cell is None or cell.value in (None, ""):
        return BLANK_LABEL
    return format_value(cell.value, cell.style.number_format).text


def filter_values(sheet: Sheet, col: int) -> list[str]:
    """Distinct display values in a filtered column (for the filter dropdown)."""
    rng = sheet.autofilter
    if rng is None:
        return []
    seen: dict[str, Any] = {}
    for r in range(rng.r1 + 1, rng.r2 + 1):
        t = display_text(sheet, r, col)
        if t not in seen:
            seen[t] = sheet.value(r, col)
    has_blanks = BLANK_LABEL in seen
    seen.pop(BLANK_LABEL, None)
    ordered = sorted(seen, key=lambda t: _rank(seen[t]))
    if has_blanks:
        ordered.append(BLANK_LABEL)
    return ordered


def compute_hidden_rows(sheet: Sheet, rng: CellRange, criteria: dict[int, set[str]]) -> set[int]:
    hidden = set()
    for r in range(rng.r1 + 1, rng.r2 + 1):
        for col, allowed in criteria.items():
            if display_text(sheet, r, col) not in allowed:
                hidden.add(r)
                break
    return hidden


def remove_duplicate_rows(sheet: Sheet, rng: CellRange, cols: list[int], has_header: bool) -> list[int]:
    """Return rows (inside rng) that duplicate an earlier row on the given columns."""
    seen = set()
    dupes = []
    start = rng.r1 + (1 if has_header else 0)
    for r in range(start, rng.r2 + 1):
        key = tuple(_rank(sheet.value(r, c)) if sheet.value(r, c) is not None else (9,) for c in cols)
        if key in seen:
            dupes.append(r)
        else:
            seen.add(key)
    return dupes
