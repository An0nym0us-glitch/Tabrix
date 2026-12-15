"""Describe the active worksheet to a language model.

Reads the engine's data model only; never modifies it. The output is plain
text with A1 addresses so that any model (whatever its training format) can
be given the same information. Size is capped so the Lite edition's small
context window is respected.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from tabrix.engine.address import CellRange, cell_name
from tabrix.engine.formula.values import ErrorValue
from tabrix.engine.numfmt import format_value
from tabrix.engine.sheet import Sheet
from tabrix.engine.sortfilter import current_region
from tabrix.engine.workbook import Workbook


@dataclass
class SheetContext:
    workbook_sheets: list[str]
    sheet_name: str
    used_range: Optional[str]
    selection: list[str]
    active_cell: str
    active_input: str
    active_value: str
    cells: list[tuple[str, str, Optional[str]]] = field(default_factory=list)  # (address, display, formula)
    truncated: bool = False
    circular: list[str] = field(default_factory=list)

    def to_prompt_text(self) -> str:
        lines = [
            f"Workbook sheets: {', '.join(self.workbook_sheets)}",
            f"Active sheet: {self.sheet_name}",
            f"Used range: {self.used_range or '(empty sheet)'}",
            f"Selection: {', '.join(self.selection)}",
            f"Active cell: {self.active_cell}" + (f" = {self.active_input}" if self.active_input else " (empty)"),
        ]
        if self.active_input.startswith("="):
            lines.append(f"Active cell result: {self.active_value}")
        if self.circular:
            lines.append(f"Circular references: {', '.join(self.circular)}")
        if self.cells:
            lines.append("Cells (address | value | formula):")
            for addr, disp, formula in self.cells:
                lines.append(f"{addr} | {disp}" + (f" | {formula}" if formula else ""))
            if self.truncated:
                lines.append("(more cells not shown)")
        return "\n".join(lines)


def _display(sheet: Sheet, r: int, c: int) -> str:
    cell = sheet.get(r, c)
    if cell is None:
        return ""
    if isinstance(cell.value, ErrorValue):
        return cell.value.code
    return format_value(cell.value, cell.style.number_format).text


def build_context(wb: Workbook, sheet: Sheet, selection: list[CellRange], active: tuple[int, int],
                  max_cells: int = 400) -> SheetContext:
    ar, ac = active
    active_cell = sheet.get(ar, ac)
    used = sheet.used_range()
    ctx = SheetContext(
        workbook_sheets=[s.name for s in wb.sheets], sheet_name=sheet.name,
        used_range=used.to_a1() if used else None,
        selection=[r.to_a1() for r in selection] or [cell_name(ar, ac)],
        active_cell=cell_name(ar, ac),
        active_input=active_cell.input_text if active_cell else "",
        active_value=_display(sheet, ar, ac),
        circular=[wb.describe_key(k) for k in sorted(wb.circular_cells) if k[0] == sheet.id][:10],
    )
    # Priority: the region around the active cell, then the selection, then the rest of the used range.
    regions: list[CellRange] = []
    if active_cell is not None:
        regions.append(current_region(sheet, ar, ac))
    regions.extend(s for s in selection if s.area <= max_cells * 4)
    if used is not None:
        regions.append(used)
    seen: set[tuple[int, int]] = set()
    for region in regions:
        for r, c, cell in sheet.iter_range(region):
            if (r, c) in seen or (cell.value is None and cell.formula is None):
                continue
            if len(ctx.cells) >= max_cells:
                ctx.truncated = True
                break
            seen.add((r, c))
            ctx.cells.append((cell_name(r, c), _display(sheet, r, c), cell.formula))
        if ctx.truncated:
            break
    order = {addr: i for i, addr in enumerate(a for a, _, _ in ctx.cells)}
    ctx.cells.sort(key=lambda t: order[t[0]])
    return ctx
