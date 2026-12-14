"""Find and replace."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterator, Optional

from .numfmt import format_value
from .sheet import Cell, Sheet


@dataclass
class FindOptions:
    text: str
    match_case: bool = False
    whole_cell: bool = False
    look_in: str = "formulas"     # formulas | values
    by_rows: bool = True
    use_wildcards: bool = True    # Excel-style * ? ~


def _pattern(opts: FindOptions) -> re.Pattern:
    if opts.use_wildcards:
        parts, i, t = [], 0, opts.text
        while i < len(t):
            ch = t[i]
            if ch == "~" and i + 1 < len(t) and t[i + 1] in "*?~":
                parts.append(re.escape(t[i + 1]))
                i += 2
                continue
            parts.append(".*?" if ch == "*" else "." if ch == "?" else re.escape(ch))
            i += 1
        body = "".join(parts)
    else:
        body = re.escape(opts.text)
    if opts.whole_cell:
        body = "^" + body + "$"
    return re.compile(body, 0 if opts.match_case else re.IGNORECASE)


def searchable_text(cell: Cell, look_in: str) -> str:
    if look_in == "formulas" and cell.formula is not None:
        return cell.formula
    if look_in == "formulas":
        return cell.input_text
    return format_value(cell.value, cell.style.number_format).text


def find_all(sheet: Sheet, opts: FindOptions) -> list[tuple[int, int]]:
    if not opts.text:
        return []
    rx = _pattern(opts)
    hits = [(r, c) for (r, c), cell in sheet.cells.items()
            if (cell.formula is not None or cell.value is not None) and rx.search(searchable_text(cell, opts.look_in))]
    hits.sort(key=(lambda k: (k[0], k[1])) if opts.by_rows else (lambda k: (k[1], k[0])))
    return hits


def find_next(sheet: Sheet, opts: FindOptions, after: tuple[int, int], backwards: bool = False) -> Optional[tuple[int, int]]:
    hits = find_all(sheet, opts)
    if not hits:
        return None
    key = (lambda k: (k[0], k[1])) if opts.by_rows else (lambda k: (k[1], k[0]))
    cur = key(after)
    if backwards:
        prev = [h for h in hits if key(h) < cur]
        return prev[-1] if prev else hits[-1]
    nxt = [h for h in hits if key(h) > cur]
    return nxt[0] if nxt else hits[0]


def replace_text(cell_text: str, opts: FindOptions, replacement: str) -> str:
    rx = _pattern(opts)
    return rx.sub(lambda _m: replacement, cell_text)


def iter_replacements(sheet: Sheet, opts: FindOptions, replacement: str) -> Iterator[tuple[int, int, str]]:
    """Yield (row, col, new_input_text) for every cell a Replace All would change."""
    opts = FindOptions(opts.text, opts.match_case, opts.whole_cell, "formulas", opts.by_rows, opts.use_wildcards)
    for r, c in find_all(sheet, opts):
        cell = sheet.get(r, c)
        old = searchable_text(cell, "formulas")
        new = replace_text(old, opts, replacement)
        if new != old:
            yield r, c, new
