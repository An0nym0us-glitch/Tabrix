"""Copy / cut / paste of cell blocks, independent of any GUI clipboard."""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from typing import Optional

from .address import CellRange
from .numfmt import format_value
from .refs import translate
from .sheet import Cell, Sheet


@dataclass
class ClipData:
    source_sheet_id: int
    source: CellRange
    cells: dict[tuple[int, int], Cell] = field(default_factory=dict)  # offsets within the block
    col_widths: dict[int, int] = field(default_factory=dict)
    cut: bool = False
    text: str = ""  # tab-separated display text, for the system clipboard

    @property
    def rows(self) -> int:
        return self.source.rows

    @property
    def cols(self) -> int:
        return self.source.cols


def copy_range(sheet: Sheet, rng: CellRange, cut: bool = False) -> ClipData:
    data = ClipData(sheet.id, rng, cut=cut)
    lines = []
    for r in range(rng.r1, rng.r2 + 1):
        row_text = []
        for c in range(rng.c1, rng.c2 + 1):
            cell = sheet.get(r, c)
            if cell is not None:
                data.cells[(r - rng.r1, c - rng.c1)] = cell.copy()
                row_text.append(format_value(cell.value, cell.style.number_format).text)
            else:
                row_text.append("")
        lines.append("\t".join(row_text))
    for c in range(rng.c1, rng.c2 + 1):
        if c in sheet.col_widths:
            data.col_widths[c - rng.c1] = sheet.col_widths[c]
    data.text = "\r\n".join(lines) + "\r\n"
    return data


def parse_tsv(text: str) -> list[list[str]]:
    """Parse tab-separated text from another application (Excel, browsers...)."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if text.endswith("\n"):
        text = text[:-1]
    if "\t" not in text and "\n" not in text:
        return [[text]]
    reader = csv.reader(io.StringIO(text), delimiter="\t", quotechar='"')
    return [row for row in reader]


def plan_paste(clip: ClipData, dest_r: int, dest_c: int, target: Optional[CellRange] = None,
               mode: str = "all") -> dict[tuple[int, int], Optional[Cell]]:
    """Compute destination cells for a paste.

    ``mode``: ``all`` | ``values`` | ``formulas`` | ``formats``. If ``target`` is a
    selection that is an exact multiple of the copied block, the block is tiled.
    Returns {(row, col): Cell or None}; the caller merges with existing styles.
    """
    reps_r = reps_c = 1
    if target is not None and target.rows % clip.rows == 0 and target.cols % clip.cols == 0:
        reps_r, reps_c = target.rows // clip.rows, target.cols // clip.cols
    out: dict[tuple[int, int], Optional[Cell]] = {}
    for tr in range(reps_r):
        for tc in range(reps_c):
            base_r = dest_r + tr * clip.rows
            base_c = dest_c + tc * clip.cols
            for i in range(clip.rows):
                for j in range(clip.cols):
                    src = clip.cells.get((i, j))
                    r, c = base_r + i, base_c + j
                    if src is None:
                        out[(r, c)] = None
                        continue
                    cell = src.copy()
                    if cell.formula is not None:
                        if mode == "values":
                            cell.formula = None
                            cell.cached = None
                        elif not clip.cut:
                            cell.formula = translate(cell.formula, r - (clip.source.r1 + i), c - (clip.source.c1 + j))
                    out[(r, c)] = cell
    return out
