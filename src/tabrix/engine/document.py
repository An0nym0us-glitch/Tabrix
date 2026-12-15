"""A document = a workbook + its undo history + file identity.

This is the single API the UI uses to change spreadsheet content. Every method
here records an undoable command. The class contains no Qt code.
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from . import refs
from .address import MAX_COLS, MAX_ROWS, CellRange
from .chart import Chart, _chart_ids
from .clipboard import ClipData, copy_range, parse_tsv, plan_paste
from .commands import CellsChange, Snapshot, UndoStack
from .find import FindOptions, iter_replacements
from .formula import ParseError, TokenizeError, parse
from .numfmt import parse_input
from .sheet import Cell, Sheet
from .sortfilter import SortKey, compute_hidden_rows, remove_duplicate_rows, sorted_row_order
from .style import DEFAULT_STYLE, CellStyle
from .workbook import Workbook, WorkbookError

log = logging.getLogger(__name__)


class FormulaSyntaxError(ValueError):
    pass


def check_formula(text: str) -> None:
    """Raise FormulaSyntaxError with a readable message if a formula cannot be parsed."""
    try:
        parse(text)
    except (ParseError, TokenizeError) as exc:
        raise FormulaSyntaxError(str(exc)) from exc


class Document:
    def __init__(self, workbook: Optional[Workbook] = None, path: Optional[Path] = None):
        self.wb = workbook or Workbook()
        self.path: Optional[Path] = path
        self.undo = UndoStack(self.wb)
        self.file_format: str = "xlsx"
        self.load_warnings: list[str] = []

    # ------------------------------------------------------------------ identity
    @property
    def title(self) -> str:
        return self.path.name if self.path else "Book1"

    @property
    def modified(self) -> bool:
        return not self.undo.is_clean

    def mark_saved(self, path: Path, fmt: str) -> None:
        self.path = path
        self.file_format = fmt
        self.undo.set_clean()

    @contextmanager
    def group(self, label: str):
        """Make every edit inside the block a single undo step. On error, the edits are rolled back."""
        self.undo.begin_group(label)
        try:
            yield
        except BaseException:
            self.undo.end_group(commit=False)
            raise
        self.undo.end_group(commit=True)

    # ------------------------------------------------------------------ primitive
    def _commit_cells(self, label: str, sheet: Sheet, new_cells: dict[tuple[int, int], Optional[Cell]]) -> None:
        changes = {}
        for (r, c), new in new_cells.items():
            old = sheet.get(r, c)
            old_copy = old.copy() if old else None
            if new is not None and new.is_empty:
                new = None
            if old_copy is None and new is None:
                continue
            changes[(sheet.id, r, c)] = (old_copy, new)
        if not changes:
            return
        cmd = CellsChange(label, changes)
        cmd.apply(self.wb)
        self.undo.push(cmd)

    def _snapshot(self, label: str, action: Callable[[], Any]) -> Any:
        snap = Snapshot(label, self.wb)
        try:
            result = action()
        except Exception:
            Snapshot._restore(self.wb, snap.before)
            raise
        self.undo.push(snap.finish(self.wb))
        return result

    # ------------------------------------------------------------------ cell content
    def cell_from_input(self, sheet: Sheet, r: int, c: int, text: str) -> Optional[Cell]:
        old = sheet.get(r, c)
        style = old.style if old else DEFAULT_STYLE
        note = old.note if old else None
        p = parse_input(text)
        if p.kind == "empty":
            return Cell(style=style, note=note) if (style is not DEFAULT_STYLE or note) else None
        if p.kind == "formula":
            check_formula(p.formula)
            return Cell(formula=p.formula, style=style, note=note)
        if p.number_format and style.number_format == "General":
            style = style.with_(number_format=p.number_format)
        return Cell(value=p.value, style=style, note=note)

    def set_input(self, sheet: Sheet, r: int, c: int, text: str) -> None:
        """Commit what the user typed into a cell. Raises FormulaSyntaxError for bad formulas."""
        self._commit_cells("Typing", sheet, {(r, c): self.cell_from_input(sheet, r, c, text)})

    def set_input_many(self, sheet: Sheet, cells: Iterable[tuple[int, int]], text: str, label: str = "Typing") -> None:
        """Ctrl+Enter: put the same input in every selected cell (formulas are translated)."""
        cells = list(cells)
        if not cells:
            return
        base_r, base_c = cells[0]
        out = {}
        for r, c in cells:
            t = refs.translate(text, r - base_r, c - base_c) if text.startswith("=") else text
            out[(r, c)] = self.cell_from_input(sheet, r, c, t)
        self._commit_cells(label, sheet, out)

    def clear(self, sheet: Sheet, ranges: list[CellRange], what: str = "contents") -> None:
        """what: contents | formats | notes | all."""
        out = {}
        for rng in ranges:
            for r, c, cell in list(sheet.iter_range(rng)):
                new = cell.copy()
                if what in ("contents", "all"):
                    new.value, new.formula, new.cached, new.error_detail = None, None, None, None
                if what in ("formats", "all"):
                    new.style = DEFAULT_STYLE
                if what in ("notes", "all"):
                    new.note = None
                out[(r, c)] = new
        label = {"contents": "Clear Contents", "formats": "Clear Formats", "notes": "Clear Notes"}.get(what, "Clear All")
        self._commit_cells(label, sheet, out)

    def set_note(self, sheet: Sheet, r: int, c: int, note: Optional[str]) -> None:
        old = sheet.get(r, c)
        new = old.copy() if old else Cell()
        new.note = note or None
        self._commit_cells("Edit Note" if note else "Delete Note", sheet, {(r, c): new})

    # ------------------------------------------------------------------ formatting
    def apply_style(self, sheet: Sheet, ranges: list[CellRange], label: str = "Format Cells",
                    fn: Optional[Callable[[CellStyle], CellStyle]] = None, **changes) -> None:
        """Change style properties on every cell in the ranges (also empty cells)."""
        updater = fn or (lambda st: st.with_(**changes))
        out = {}
        for rng in ranges:
            rng = self._clip_to_data(sheet, rng)
            for r, c in rng.cells():
                old = sheet.get(r, c)
                new = old.copy() if old else Cell()
                new.style = updater(new.style)
                out[(r, c)] = new
        self._commit_cells(label, sheet, out)

    def _clip_to_data(self, sheet: Sheet, rng: CellRange) -> CellRange:
        """Whole-row/column selections are limited to the used area (we don't store 17 billion cells)."""
        if rng.area <= 200_000:
            return rng
        max_r, max_c = sheet.used_bounds()
        return CellRange(rng.r1, rng.c1, max(rng.r1, min(rng.r2, max_r)), max(rng.c1, min(rng.c2, max_c)))

    def apply_borders(self, sheet: Sheet, rng: CellRange, kind: str, side=None) -> None:
        """kind: all | outside | top | bottom | left | right | none | thick_outside."""
        from .style import BorderSide
        side = side or BorderSide()
        thick = BorderSide("medium", side.color)
        rng = self._clip_to_data(sheet, rng)

        def update(r, c, st: CellStyle) -> CellStyle:
            ch = {}
            if kind == "none":
                return st.with_(border_top=None, border_bottom=None, border_left=None, border_right=None)
            s = thick if kind == "thick_outside" else side
            if kind == "all":
                return st.with_(border_top=side, border_bottom=side, border_left=side, border_right=side)
            if kind in ("outside", "thick_outside"):
                if r == rng.r1:
                    ch["border_top"] = s
                if r == rng.r2:
                    ch["border_bottom"] = s
                if c == rng.c1:
                    ch["border_left"] = s
                if c == rng.c2:
                    ch["border_right"] = s
            elif kind == "top" and r == rng.r1:
                ch["border_top"] = s
            elif kind == "bottom" and r == rng.r2:
                ch["border_bottom"] = s
            elif kind == "left" and c == rng.c1:
                ch["border_left"] = s
            elif kind == "right" and c == rng.c2:
                ch["border_right"] = s
            return st.with_(**ch) if ch else st

        out = {}
        for r, c in rng.cells():
            old = sheet.get(r, c)
            new = old.copy() if old else Cell()
            new.style = update(r, c, new.style)
            out[(r, c)] = new
        self._commit_cells("Borders", sheet, out)

    def paste_format(self, sheet: Sheet, src_sheet: Sheet, src: CellRange, dest: CellRange) -> None:
        """Format Painter: repeat the source block's styles over the destination."""
        out = {}
        for r, c in self._clip_to_data(sheet, dest).cells():
            sr = src.r1 + (r - dest.r1) % src.rows
            sc = src.c1 + (c - dest.c1) % src.cols
            scell = src_sheet.get(sr, sc)
            old = sheet.get(r, c)
            new = old.copy() if old else Cell()
            new.style = scell.style if scell else DEFAULT_STYLE
            out[(r, c)] = new
        self._commit_cells("Format Painter", sheet, out)

    # ------------------------------------------------------------------ clipboard
    def copy(self, sheet: Sheet, rng: CellRange, cut: bool = False) -> ClipData:
        return copy_range(sheet, self._clip_to_data(sheet, rng), cut)

    def paste(self, sheet: Sheet, clip: ClipData, dest_r: int, dest_c: int, target: Optional[CellRange] = None,
              mode: str = "all") -> CellRange:
        plan = plan_paste(clip, dest_r, dest_c, target, mode)
        out: dict[tuple[int, int], Optional[Cell]] = {}
        src_sheet = self.wb.sheet_by_id(clip.source_sheet_id)
        if clip.cut and src_sheet is not None:
            for r, c in clip.source.cells():
                if src_sheet is sheet:
                    out[(r, c)] = None
        for (r, c), cell in plan.items():
            if r >= MAX_ROWS or c >= MAX_COLS:
                continue
            existing = sheet.get(r, c)
            if mode == "formats":
                new = existing.copy() if existing else Cell()
                new.style = cell.style if cell else DEFAULT_STYLE
            elif mode in ("values", "formulas"):
                new = existing.copy() if existing else Cell()
                new.value = cell.value if cell else None
                new.formula = cell.formula if cell else None
                new.cached = None
            else:
                new = cell
            out[(r, c)] = new

        def act():
            with self.wb.batch():
                if clip.cut and src_sheet is not None and src_sheet is not sheet:
                    for r, c in clip.source.cells():
                        self.wb.set_cell(src_sheet, r, c, None)
                for (r, c), cell in out.items():
                    self.wb.set_cell(sheet, r, c, cell)
        if clip.cut and src_sheet is not None and src_sheet is not sheet:
            self._snapshot("Paste", act)
        else:
            self._commit_cells("Paste", sheet, out)
        rows = max(r for r, _ in plan) if plan else dest_r
        cols = max(c for _, c in plan) if plan else dest_c
        return CellRange(dest_r, dest_c, rows, cols)

    def paste_text(self, sheet: Sheet, text: str, dest_r: int, dest_c: int) -> CellRange:
        """Paste plain/tab-separated text from another application."""
        grid = parse_tsv(text)
        out = {}
        for i, row in enumerate(grid):
            for j, val in enumerate(row):
                r, c = dest_r + i, dest_c + j
                if r < MAX_ROWS and c < MAX_COLS:
                    try:
                        out[(r, c)] = self.cell_from_input(sheet, r, c, val)
                    except Exception:
                        out[(r, c)] = Cell(value=val)
        self._commit_cells("Paste", sheet, out)
        return CellRange(dest_r, dest_c, dest_r + max(len(grid) - 1, 0), dest_c + max((len(r) for r in grid), default=1) - 1)

    def fill(self, sheet: Sheet, rng: CellRange, direction: str) -> None:
        """Fill Down/Right/Up/Left: copy the edge row/column across the range."""
        out = {}
        for r, c in rng.cells():
            if direction == "down":
                sr, sc = rng.r1, c
            elif direction == "up":
                sr, sc = rng.r2, c
            elif direction == "right":
                sr, sc = r, rng.c1
            else:
                sr, sc = r, rng.c2
            if (sr, sc) == (r, c):
                continue
            src = sheet.get(sr, sc)
            if src is None:
                out[(r, c)] = None
                continue
            new = src.copy()
            if new.formula:
                new.formula = refs.translate(new.formula, r - sr, c - sc)
            out[(r, c)] = new
        self._commit_cells("Fill", sheet, out)

    def autofill(self, sheet: Sheet, src: CellRange, target: CellRange) -> None:
        """Fill-handle drag: extend ``src`` over ``target`` (which contains src).

        Numeric runs of two or more cells continue as a linear series; a single
        number or text is repeated; formulas are translated; patterns tile.
        """
        if target == src:
            return
        vertical = target.cols == src.cols and (target.r1 < src.r1 or target.r2 > src.r2)
        out: dict[tuple[int, int], Optional[Cell]] = {}
        if vertical:
            lines = [[(r, c) for r in range(src.r1, src.r2 + 1)] for c in range(src.c1, src.c2 + 1)]
            dests = [(r for r in range(src.r2 + 1, target.r2 + 1)), (r for r in range(src.r1 - 1, target.r1 - 1, -1))]
        else:
            lines = [[(r, c) for c in range(src.c1, src.c2 + 1)] for r in range(src.r1, src.r2 + 1)]
            dests = [(c for c in range(src.c2 + 1, target.c2 + 1)), (c for c in range(src.c1 - 1, target.c1 - 1, -1))]
        dests = [list(d) for d in dests]
        for line in lines:
            cells = [sheet.get(r, c) for r, c in line]
            nums = [cl.value for cl in cells if cl is not None and cl.formula is None
                    and isinstance(cl.value, float)]
            series = len(nums) == len(cells) and len(cells) >= 2
            step = (nums[-1] - nums[0]) / (len(nums) - 1) if series else 0.0
            for direction, positions in enumerate(dests):
                for k, pos in enumerate(positions):
                    n = len(line)
                    idx = (k % n) if direction == 0 else (n - 1 - (k % n))
                    sr, sc = line[idx]
                    r, c = (pos, sc) if vertical else (sr, pos)
                    src_cell = cells[idx]
                    if src_cell is None:
                        out[(r, c)] = None
                        continue
                    new = src_cell.copy()
                    if series:
                        offset = (k + 1) if direction == 0 else -(k + 1)
                        base = nums[-1] if direction == 0 else nums[0]
                        new.value = base + step * offset
                    elif new.formula:
                        new.formula = refs.translate(new.formula, r - sr, c - sc)
                    out[(r, c)] = new
        self._commit_cells("AutoFill", sheet, out)

    # ------------------------------------------------------------------ rows / columns
    def _shift_cells(self, sheet: Sheet, axis: str, at: int, count: int) -> None:
        """Move cells and geometry on ``sheet`` and rewrite formulas workbook-wide."""
        new_cells: dict[tuple[int, int], Cell] = {}
        for (r, c), cell in sheet.cells.items():
            pos = r if axis == "row" else c
            if count < 0 and at <= pos < at - count:
                continue  # deleted
            if pos >= at:
                pos += count
            new_cells[(pos, c) if axis == "row" else (r, pos)] = cell
        sheet.cells = new_cells

        def shift_map(d: dict[int, int]) -> dict[int, int]:
            out = {}
            for k, v in d.items():
                if count < 0 and at <= k < at - count:
                    continue
                out[k + count if k >= at else k] = v
            return out

        def shift_set(s: set[int]) -> set[int]:
            return {k + count if k >= at else k for k in s if not (count < 0 and at <= k < at - count)}

        if axis == "row":
            sheet.row_heights = shift_map(sheet.row_heights)
            sheet.hidden_rows = shift_set(sheet.hidden_rows)
        else:
            sheet.col_widths = shift_map(sheet.col_widths)
            sheet.hidden_cols = shift_set(sheet.hidden_cols)
        sheet.autofilter = None if sheet.autofilter is None else self._shift_range(sheet.autofilter, axis, at, count)
        charts = []
        for ch in sheet.charts:
            src = self._shift_range(ch.source, axis, at, count)
            if src is None:
                continue  # its data was deleted
            ar, ac = ch.anchor
            if axis == "row" and ar >= at:
                ar = max(at, ar + count)
            elif axis == "col" and ac >= at:
                ac = max(at, ac + count)
            charts.append(ch.with_(source=src, anchor=(ar, ac)))
        sheet.charts = charts
        if sheet.autofilter is None:
            sheet.filter_criteria.clear()
        shifter = refs.shift_rows if axis == "row" else refs.shift_cols
        for sh in self.wb.sheets:
            for key, cell in list(sh.cells.items()):
                if cell.formula:
                    nf = shifter(cell.formula, sh.name, sheet.name, at, count)
                    if nf != cell.formula:
                        new = cell.copy()
                        new.formula = nf
                        sh.cells[key] = new
        self.wb.rebuild()

    @staticmethod
    def _shift_range(rng: CellRange, axis: str, at: int, count: int) -> Optional[CellRange]:
        a, b = (rng.r1, rng.r2) if axis == "row" else (rng.c1, rng.c2)
        a2, b2 = refs._shift_span(a, b, at, count, MAX_ROWS if axis == "row" else MAX_COLS)
        if a2 is None:
            return None
        return CellRange(a2, rng.c1, b2, rng.c2) if axis == "row" else CellRange(rng.r1, a2, rng.r2, b2)

    def insert_rows(self, sheet: Sheet, at: int, count: int = 1) -> None:
        self._snapshot("Insert Rows", lambda: self._shift_cells(sheet, "row", at, count))

    def delete_rows(self, sheet: Sheet, at: int, count: int = 1) -> None:
        self._snapshot("Delete Rows", lambda: self._shift_cells(sheet, "row", at, -count))

    def insert_cols(self, sheet: Sheet, at: int, count: int = 1) -> None:
        self._snapshot("Insert Columns", lambda: self._shift_cells(sheet, "col", at, count))

    def delete_cols(self, sheet: Sheet, at: int, count: int = 1) -> None:
        self._snapshot("Delete Columns", lambda: self._shift_cells(sheet, "col", at, -count))

    def set_col_widths(self, sheet: Sheet, cols: Iterable[int], width: Optional[int]) -> None:
        def act():
            for c in cols:
                if width is None:
                    sheet.col_widths.pop(c, None)
                else:
                    sheet.col_widths[c] = max(0, int(width))
        self._snapshot("Column Width", act)

    def set_row_heights(self, sheet: Sheet, rows: Iterable[int], height: Optional[int]) -> None:
        def act():
            for r in rows:
                if height is None:
                    sheet.row_heights.pop(r, None)
                else:
                    sheet.row_heights[r] = max(0, int(height))
        self._snapshot("Row Height", act)

    def set_hidden(self, sheet: Sheet, axis: str, indices: Iterable[int], hidden: bool) -> None:
        target = sheet.hidden_rows if axis == "row" else sheet.hidden_cols
        idx = list(indices)

        def act():
            for i in idx:
                (target.add if hidden else target.discard)(i)
        self._snapshot("Hide" if hidden else "Unhide", act)

    # ------------------------------------------------------------------ sheets
    def add_sheet(self, name: Optional[str] = None, index: Optional[int] = None) -> Sheet:
        return self._snapshot("Insert Sheet", lambda: self.wb.add_sheet(name, index))

    def remove_sheet(self, sheet: Sheet) -> None:
        def act():
            name = sheet.name
            self.wb.remove_sheet(sheet)
            for sh in self.wb.sheets:
                for key, cell in list(sh.cells.items()):
                    if cell.formula and refs.references_sheet(cell.formula, name):
                        new = cell.copy()
                        new.formula = refs.invalidate_sheet(cell.formula, name)
                        sh.cells[key] = new
            self.wb.rebuild()
        self._snapshot("Delete Sheet", act)

    def rename_sheet(self, sheet: Sheet, new_name: str) -> None:
        old = sheet.name
        if old == new_name:
            return

        def act():
            err = self.wb.validate_sheet_name(new_name)
            if err:
                raise WorkbookError(err)
            other = self.wb.sheet_by_name(new_name)
            if other is not None and other is not sheet:
                raise WorkbookError(f"A sheet named '{new_name}' already exists.")
            for sh in self.wb.sheets:
                for key, cell in list(sh.cells.items()):
                    if cell.formula and refs.references_sheet(cell.formula, old):
                        new = cell.copy()
                        new.formula = refs.rename_sheet(cell.formula, old, new_name)
                        sh.cells[key] = new
            self.wb.rename_sheet(sheet, new_name)
        self._snapshot("Rename Sheet", act)

    def move_sheet(self, sheet: Sheet, index: int) -> None:
        self._snapshot("Move Sheet", lambda: self.wb.move_sheet(sheet, index))

    def duplicate_sheet(self, sheet: Sheet) -> Sheet:
        def act():
            base = sheet.name[:27]
            n = 2
            name = f"{base} ({n})"
            while self.wb.sheet_by_name(name):
                n += 1
                name = f"{base} ({n})"
            new = Sheet(name, {k: v.copy() for k, v in sheet.cells.items()}, dict(sheet.col_widths),
                        dict(sheet.row_heights), set(sheet.hidden_rows), set(sheet.hidden_cols), sheet.show_gridlines,
                        sheet.tab_color)
            new.charts = [ch.with_(id=next(_chart_ids)) for ch in sheet.charts]
            return self.wb.add_sheet(index=self.wb.sheets.index(sheet) + 1, sheet=new)
        return self._snapshot("Duplicate Sheet", act)

    # ------------------------------------------------------------------ charts
    def add_chart(self, sheet: Sheet, chart: Chart) -> Chart:
        self._snapshot("Insert Chart", lambda: sheet.charts.append(chart))
        return chart

    def update_chart(self, sheet: Sheet, chart_id: int, label: str = "Chart", **changes) -> Optional[Chart]:
        for i, ch in enumerate(sheet.charts):
            if ch.id == chart_id:
                new = ch.with_(**changes)
                if new == ch:
                    return ch

                def act(i=i, new=new):
                    sheet.charts[i] = new
                self._snapshot(label, act)
                return new
        return None

    def remove_chart(self, sheet: Sheet, chart_id: int) -> None:
        if any(ch.id == chart_id for ch in sheet.charts):
            self._snapshot("Delete Chart",
                           lambda: setattr(sheet, "charts", [c for c in sheet.charts if c.id != chart_id]))

    def set_sheet_option(self, sheet: Sheet, label: str, **attrs) -> None:
        self._snapshot(label, lambda: [setattr(sheet, k, v) for k, v in attrs.items()])

    # ------------------------------------------------------------------ data
    def sort(self, sheet: Sheet, rng: CellRange, keys: list[SortKey], has_header: bool) -> None:
        data = CellRange(rng.r1 + 1, rng.c1, rng.r2, rng.c2) if has_header else rng
        if data.rows < 2:
            return
        order = sorted_row_order(sheet, data, keys)
        out = {}
        for new_r, src_r in zip(range(data.r1, data.r2 + 1), order):
            for c in range(data.c1, data.c2 + 1):
                src = sheet.get(src_r, c)
                if src is None:
                    out[(new_r, c)] = None
                    continue
                new = src.copy()
                if new.formula:
                    new.formula = refs.translate(new.formula, new_r - src_r, 0)
                out[(new_r, c)] = new
        self._commit_cells("Sort", sheet, out)

    def set_autofilter(self, sheet: Sheet, rng: Optional[CellRange]) -> None:
        def act():
            if sheet.autofilter is not None:
                sheet.hidden_rows -= set(range(sheet.autofilter.r1 + 1, sheet.autofilter.r2 + 1))
            sheet.autofilter = rng
            sheet.filter_criteria = {}
        self._snapshot("Filter" if rng else "Remove Filter", act)

    def apply_filter(self, sheet: Sheet, col: int, allowed: Optional[set[str]]) -> None:
        """Show only rows whose display value in ``col`` is in ``allowed`` (None clears)."""
        rng = sheet.autofilter
        if rng is None:
            return

        def act():
            if allowed is None:
                sheet.filter_criteria.pop(col, None)
            else:
                sheet.filter_criteria[col] = set(allowed)
            sheet.hidden_rows -= set(range(rng.r1 + 1, rng.r2 + 1))
            sheet.hidden_rows |= compute_hidden_rows(sheet, rng, sheet.filter_criteria)
        self._snapshot("Filter", act)

    def clear_filters(self, sheet: Sheet) -> None:
        rng = sheet.autofilter
        if rng is None:
            return

        def act():
            sheet.filter_criteria = {}
            sheet.hidden_rows -= set(range(rng.r1 + 1, rng.r2 + 1))
        self._snapshot("Clear Filter", act)

    def remove_duplicates(self, sheet: Sheet, rng: CellRange, cols: list[int], has_header: bool) -> int:
        dupes = set(remove_duplicate_rows(sheet, rng, cols, has_header))
        if not dupes:
            return 0
        keep = [r for r in range(rng.r1, rng.r2 + 1) if r not in dupes]
        out = {}
        for new_r, src_r in enumerate(keep, start=rng.r1):
            for c in range(rng.c1, rng.c2 + 1):
                src = sheet.get(src_r, c)
                out[(new_r, c)] = src.copy() if src else None
        for r in range(rng.r1 + len(keep), rng.r2 + 1):
            for c in range(rng.c1, rng.c2 + 1):
                out[(r, c)] = None
        self._commit_cells("Remove Duplicates", sheet, out)
        return len(dupes)

    def replace_all(self, sheet: Sheet, opts: FindOptions, replacement: str) -> int:
        out = {}
        for r, c, text in iter_replacements(sheet, opts, replacement):
            try:
                out[(r, c)] = self.cell_from_input(sheet, r, c, text)
            except FormulaSyntaxError:
                continue  # skip replacements that would produce an invalid formula
        self._commit_cells("Replace", sheet, out)
        return len(out)
