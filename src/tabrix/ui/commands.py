"""Spreadsheet commands shared by the ribbon, context menus and keyboard shortcuts.

Each command reads the current selection from the main window and performs
one undoable Document operation.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QInputDialog, QMenu, QMessageBox

from tabrix import APP_NAME
from tabrix.engine.address import MAX_COLS, MAX_ROWS, CellRange, cell_name
from tabrix.engine.numfmt import PRESETS, adjust_decimals
from tabrix.engine.sortfilter import SortKey, current_region, guess_has_header
from tabrix.engine.style import BorderSide, CellStyle

from .ribbon.ribbon import themed_action

if TYPE_CHECKING:
    from .main_window import MainWindow

# Number format choices for the ribbon combo (label -> code)
NUMBER_FORMATS = list(PRESETS.items())


class SheetCommands:
    def __init__(self, win: "MainWindow"):
        self.win = win
        self.painter_source: Optional[tuple[int, CellRange]] = None
        self.last_fill = "#FFFF00"
        self.last_font_color = "#C00000"
        self._build_actions()

    # ------------------------------------------------------------------ context
    @property
    def doc(self):
        return self.win.doc

    @property
    def sheet(self):
        return self.win.current_sheet

    @property
    def grid(self):
        return self.win.grid

    @property
    def ranges(self) -> list[CellRange]:
        return list(self.grid.sel.ranges)

    def _active_style(self) -> CellStyle:
        cell = self.sheet.get(*self.grid.sel.active)
        return cell.style if cell else CellStyle()

    def _commit_pending_edit(self) -> bool:
        return not self.grid.editing or self.grid.commit_edit(move=(0, 0))

    def _done(self) -> None:
        self.grid.refresh()
        self.win._on_selection()

    def _style(self, label: str, **changes) -> None:
        if not self._commit_pending_edit():
            return
        self.doc.apply_style(self.sheet, self.ranges, label=label, **changes)
        self._done()

    # ------------------------------------------------------------------ actions
    def _build_actions(self) -> None:
        w = self.win
        A = lambda *a, **k: self._register(themed_action(w, *a, **k))  # noqa: E731
        self.bold = A("Bold", "bold", self.toggle_bold, "Ctrl+B", checkable=True)
        self.italic = A("Italic", "italic", self.toggle_italic, "Ctrl+I", checkable=True)
        self.underline = A("Underline", "underline", self.toggle_underline, "Ctrl+U", checkable=True)
        self.strike = A("Strikethrough", "strikethrough", self.toggle_strike, "Ctrl+5", checkable=True)
        self.align_left = A("Align Left", "align-left", lambda: self.set_h_align("left"), checkable=True)
        self.align_center = A("Center", "align-center", lambda: self.set_h_align("center"), checkable=True)
        self.align_right = A("Align Right", "align-right", lambda: self.set_h_align("right"), checkable=True)
        self.align_top = A("Top Align", "align-vertical-justify-start", lambda: self.set_v_align("top"), checkable=True)
        self.align_middle = A("Middle Align", "align-vertical-justify-center", lambda: self.set_v_align("center"),
                              checkable=True)
        self.align_bottom = A("Bottom Align", "align-vertical-justify-end", lambda: self.set_v_align("bottom"),
                              checkable=True)
        self.wrap = A("Wrap Text", "wrap-text", self.toggle_wrap, checkable=True)
        self.indent_more = A("Increase Indent", "indent-increase", lambda: self.change_indent(1))
        self.indent_less = A("Decrease Indent", "indent-decrease", lambda: self.change_indent(-1))
        self.currency = A("Accounting Number Format", "dollar-sign", lambda: self.set_number_format("$#,##0.00"),
                          "Ctrl+Shift+$")
        self.percent = A("Percent Style", "percent", lambda: self.set_number_format("0%"), "Ctrl+Shift+%")
        self.comma = A("Comma Style", "hash", lambda: self.set_number_format("#,##0.00"))
        self.dec_more = A("Increase Decimal", "decimals-arrow-right", lambda: self.change_decimals(1))
        self.dec_less = A("Decrease Decimal", "decimals-arrow-left", lambda: self.change_decimals(-1))
        self.grow_font = A("Increase Font Size", "a-large-small", lambda: self.change_font_size(1),
                           "Ctrl+Shift+>")
        self.fill_color = A("Fill Color", "paint-bucket", lambda: self.set_fill(self.last_fill))
        self.font_color = A("Font Color", "baseline", lambda: self.set_font_color(self.last_font_color))
        self.borders = A("Bottom Border", "grid-2x2", lambda: self.border("bottom"))
        self.format_painter = A("Format Painter", "paintbrush", self.start_format_painter, checkable=True,
                                tip="Format Painter: copy formatting from the selection to another place")
        self.autosum = A("AutoSum", "sigma", lambda: self.autosum_fn("SUM"), "Alt+=")
        self.fill_down = A("Fill Down", "arrow-down-to-line", lambda: self.fill("down"), "Ctrl+D")
        self.fill_right = A("Fill Right", "arrow-right-to-line", lambda: self.fill("right"), "Ctrl+R")
        self.sort_az = A("Sort A to Z", "arrow-down-a-z", lambda: self.quick_sort(True))
        self.sort_za = A("Sort Z to A", "arrow-down-z-a", lambda: self.quick_sort(False))
        self.insert_rows = A("Insert Sheet Rows", "between-horizontal-start", self.insert_rows_fn, "Ctrl++")
        self.insert_cols = A("Insert Sheet Columns", "between-vertical-start", self.insert_cols_fn)
        self.delete_rows = A("Delete Sheet Rows", "rows-3", self.delete_rows_fn, "Ctrl+-")
        self.delete_cols = A("Delete Sheet Columns", "columns-3", self.delete_cols_fn)
        self.clear_all = A("Clear All", "eraser", lambda: self.clear("all"))
        self.clear_formats = A("Clear Formats", "eraser", lambda: self.clear("formats"))
        self.clear_contents = A("Clear Contents", "eraser", lambda: self.clear("contents"))
        self.clear_notes = A("Clear Notes", "eraser", lambda: self.clear("notes"))
        self.paste_values = A("Paste Values", "clipboard-paste", lambda: self.paste_special("values"),
                              "Ctrl+Shift+V")
        self.paste_formulas = A("Paste Formulas", "clipboard-paste", lambda: self.paste_special("formulas"))
        self.paste_formats = A("Paste Formatting", "paintbrush", lambda: self.paste_special("formats"))
        self.edit_note = A("New/Edit Note", "sticky-note", self.edit_note_fn, "Shift+F2")
        self.delete_note = A("Delete Note", "message-square-x", lambda: self.clear("notes"))
        self.row_height = A("Row Height…", None, self.row_height_fn)
        self.col_width = A("Column Width…", None, self.col_width_fn)
        self.autofit_rows = A("AutoFit Row Height", None, self.autofit_rows_fn)
        self.autofit_cols = A("AutoFit Column Width", None, self.autofit_cols_fn)
        self.hide_rows = A("Hide Rows", "eye", lambda: self.hide("row", True), "Ctrl+9")
        self.unhide_rows = A("Unhide Rows", "eye", lambda: self.hide("row", False), "Ctrl+Shift+9")
        self.hide_cols = A("Hide Columns", "eye", lambda: self.hide("col", True), "Ctrl+0")
        self.unhide_cols = A("Unhide Columns", "eye", lambda: self.hide("col", False), "Ctrl+Shift+0")
        self.formatting_toggles = [self.bold, self.italic, self.underline, self.strike, self.align_left,
                                   self.align_center, self.align_right, self.align_top, self.align_middle,
                                   self.align_bottom, self.wrap]
        # Ctrl+Shift+= / Ctrl+= variants used on many keyboard layouts for Ctrl++
        self.insert_rows.setShortcuts([QKeySequence("Ctrl++"), QKeySequence("Ctrl+Shift+=")])

    def _register(self, act: QAction) -> QAction:
        self.win.addAction(act)
        return act

    # ------------------------------------------------------------------ state sync
    def sync(self) -> None:
        """Reflect the active cell's formatting in the toggle buttons."""
        st = self._active_style()
        for act, on in ((self.bold, st.bold), (self.italic, st.italic), (self.underline, st.underline),
                        (self.strike, st.strike), (self.align_left, st.h_align == "left"),
                        (self.align_center, st.h_align == "center"), (self.align_right, st.h_align == "right"),
                        (self.align_top, st.v_align == "top"), (self.align_middle, st.v_align == "center"),
                        (self.align_bottom, st.v_align == "bottom"), (self.wrap, st.wrap)):
            act.blockSignals(True)
            act.setChecked(on)
            act.blockSignals(False)

    # ------------------------------------------------------------------ font & alignment
    def toggle_bold(self) -> None:
        self._style("Bold", bold=not self._active_style().bold)

    def toggle_italic(self) -> None:
        self._style("Italic", italic=not self._active_style().italic)

    def toggle_underline(self) -> None:
        self._style("Underline", underline=not self._active_style().underline)

    def toggle_strike(self) -> None:
        self._style("Strikethrough", strike=not self._active_style().strike)

    def set_font_family(self, family: str) -> None:
        if family:
            self._style("Font", font_family=family)
            self.grid.setFocus()

    def set_font_size(self, text: str) -> None:
        try:
            size = float(text)
        except ValueError:
            return
        if 1 <= size <= 409:
            self._style("Font Size", font_size=size)
            self.grid.setFocus()

    def change_font_size(self, step: int) -> None:
        sizes = [8, 9, 10, 11, 12, 14, 16, 18, 20, 22, 24, 26, 28, 36, 48, 72]
        cur = self._active_style().font_size or self.doc.wb.default_font_size
        nxt = next((s for s in sizes if s > cur), cur + 2) if step > 0 else \
            next((s for s in reversed(sizes) if s < cur), max(1, cur - 1))
        self._style("Font Size", font_size=float(nxt))

    def set_h_align(self, align: str) -> None:
        cur = self._active_style().h_align
        self._style("Alignment", h_align="general" if cur == align else align)

    def set_v_align(self, align: str) -> None:
        self._style("Alignment", v_align=align)

    def toggle_wrap(self) -> None:
        self._style("Wrap Text", wrap=not self._active_style().wrap)

    def change_indent(self, step: int) -> None:
        if not self._commit_pending_edit():
            return
        self.doc.apply_style(self.sheet, self.ranges, label="Indent",
                             fn=lambda st: st.with_(indent=max(0, min(15, st.indent + step)),
                                                    h_align="left" if st.h_align == "general" else st.h_align))
        self._done()

    def set_fill(self, color: Optional[str]) -> None:
        if color:
            self.last_fill = color
        self._style("Fill Color", fill=color)

    def set_font_color(self, color: Optional[str]) -> None:
        if color:
            self.last_font_color = color
        self._style("Font Color", color=color)

    def border(self, kind: str) -> None:
        if not self._commit_pending_edit():
            return
        for rng in self.ranges:
            self.doc.apply_borders(self.sheet, rng, kind, BorderSide("thin", "#000000"))
        self._done()

    # ------------------------------------------------------------------ number formats
    def set_number_format(self, code: str) -> None:
        self._style("Number Format", number_format=code)
        self.grid.setFocus()

    def change_decimals(self, delta: int) -> None:
        if not self._commit_pending_edit():
            return
        cell = self.sheet.get(*self.grid.sel.active)
        sample = cell.value if cell else None
        self.doc.apply_style(self.sheet, self.ranges, label="Decimal Places",
                             fn=lambda st: st.with_(number_format=adjust_decimals(st.number_format, delta, sample)))
        self._done()

    # ------------------------------------------------------------------ clipboard extras
    def paste_special(self, mode: str) -> None:
        if self.win.clip is None:
            QMessageBox.information(self.win, APP_NAME, "Copy cells in TABRIX first, then use this paste option.")
            return
        r, c = self.grid.sel.current.r1, self.grid.sel.current.c1
        dest = self.doc.paste(self.sheet, self.win.clip, r, c, self.grid.sel.current, mode=mode)
        self.grid.select_range(dest, (r, c))
        self._done()

    def start_format_painter(self) -> None:
        if self.painter_source is not None:
            self.cancel_format_painter()
            return
        self.painter_source = (self.sheet.id, self.grid.sel.current)
        self.format_painter.setChecked(True)
        self.grid.viewport().setCursor(Qt.CrossCursor)
        self.win.status.set_mode("Click or drag to apply formatting (Esc to cancel)")

    def cancel_format_painter(self) -> None:
        self.painter_source = None
        self.format_painter.setChecked(False)
        self.grid.viewport().unsetCursor()
        self.win.status.set_mode("Ready")

    def finish_format_painter(self) -> None:
        """Called when a mouse selection finishes while the painter is armed."""
        if self.painter_source is None:
            return
        sid, src = self.painter_source
        src_sheet = self.doc.wb.sheet_by_id(sid)
        self.cancel_format_painter()
        if src_sheet is not None:
            self.doc.paste_format(self.sheet, src_sheet, src, self.grid.sel.current)
            self._done()

    # ------------------------------------------------------------------ editing group
    def autosum_fn(self, fn: str) -> None:
        if not self._commit_pending_edit():
            return
        sel = self.grid.sel
        if sel.is_single_cell():
            r, c = sel.active
            rng = self._numbers_adjacent(r, c)
            arg = rng.to_a1() if rng else ""
            self.grid.begin_edit(f"={fn}({arg})")
            if not arg:
                self.grid.editor.setCursorPosition(len(fn) + 2)
            return
        rng = sel.current
        with self.doc.group("AutoSum"):
            if rng.rows > 1 or rng.cols == 1:
                for c in range(rng.c1, min(rng.c2, MAX_COLS - 1) + 1):
                    self.doc.set_input(self.sheet, rng.r2 + 1, c, f"={fn}({CellRange(rng.r1, c, rng.r2, c).to_a1()})")
            else:
                self.doc.set_input(self.sheet, rng.r1, rng.c2 + 1, f"={fn}({rng.to_a1()})")
        self._done()

    def _numbers_adjacent(self, r: int, c: int) -> Optional[CellRange]:
        def is_num(rr, cc):
            v = self.sheet.value(rr, cc)
            return isinstance(v, float) and not isinstance(v, bool)
        top = r - 1
        while top >= 0 and is_num(top, c):
            top -= 1
        if top < r - 1:
            return CellRange(top + 1, c, r - 1, c)
        left = c - 1
        while left >= 0 and is_num(r, left):
            left -= 1
        if left < c - 1:
            return CellRange(r, left + 1, r, c - 1)
        return None

    def fill(self, direction: str) -> None:
        if not self._commit_pending_edit():
            return
        rng = self.grid.sel.current
        if rng.area == 1:
            # Excel: Ctrl+D on one cell copies from the cell above / Ctrl+R from the left
            if direction == "down" and rng.r1 > 0:
                rng = CellRange(rng.r1 - 1, rng.c1, rng.r1, rng.c1)
            elif direction == "right" and rng.c1 > 0:
                rng = CellRange(rng.r1, rng.c1 - 1, rng.r1, rng.c1)
            else:
                return
        self.doc.fill(self.sheet, self.doc._clip_to_data(self.sheet, rng), direction)
        self._done()

    def clear(self, what: str) -> None:
        if not self._commit_pending_edit():
            return
        self.doc.clear(self.sheet, self.ranges, what)
        self._done()

    def quick_sort(self, ascending: bool) -> None:
        if not self._commit_pending_edit():
            return
        r, c = self.grid.sel.active
        rng = self.grid.sel.current
        if rng.area == 1:
            rng = current_region(self.sheet, r, c)
        if rng.area <= 1:
            QMessageBox.information(self.win, APP_NAME, "Select a cell inside a list of data to sort it.")
            return
        rng = self.doc._clip_to_data(self.sheet, rng)
        header = guess_has_header(self.sheet, rng)
        self.doc.sort(self.sheet, rng, [SortKey(c, ascending)], has_header=header)
        self._done()

    # ------------------------------------------------------------------ cells group
    def _rows(self) -> tuple[int, int]:
        rng = self.grid.sel.current
        return rng.r1, min(rng.r2, MAX_ROWS - 1)

    def _cols(self) -> tuple[int, int]:
        rng = self.grid.sel.current
        return rng.c1, min(rng.c2, MAX_COLS - 1)

    def insert_rows_fn(self) -> None:
        if not self._commit_pending_edit():
            return
        r1, r2 = self._rows()
        self.doc.insert_rows(self.sheet, r1, min(r2 - r1 + 1, 10_000))
        self._done()

    def insert_cols_fn(self) -> None:
        if not self._commit_pending_edit():
            return
        c1, c2 = self._cols()
        self.doc.insert_cols(self.sheet, c1, min(c2 - c1 + 1, 1000))
        self._done()

    def delete_rows_fn(self) -> None:
        if not self._commit_pending_edit():
            return
        r1, r2 = self._rows()
        self.doc.delete_rows(self.sheet, r1, min(r2 - r1 + 1, MAX_ROWS - r1))
        self._done()

    def delete_cols_fn(self) -> None:
        if not self._commit_pending_edit():
            return
        c1, c2 = self._cols()
        self.doc.delete_cols(self.sheet, c1, min(c2 - c1 + 1, MAX_COLS - c1))
        self._done()

    def _target_rows(self) -> list[int]:
        rows = set()
        for rng in self.ranges:
            r2 = min(rng.r2, max(rng.r1, self.sheet.used_bounds()[0]) if rng.r2 >= MAX_ROWS - 1 else rng.r2)
            rows.update(range(rng.r1, min(r2, rng.r1 + 10_000) + 1))
        return sorted(rows)

    def _target_cols(self) -> list[int]:
        cols = set()
        for rng in self.ranges:
            cols.update(range(rng.c1, min(rng.c2, rng.c1 + 1000) + 1))
        return sorted(cols)

    def row_height_fn(self) -> None:
        r = self.grid.sel.active[0]
        pts = self.sheet.row_height(r) * 72 / 96
        val, ok = QInputDialog.getDouble(self.win, "Row Height", "Row height (points):", round(pts, 2), 0, 409, 2)
        if ok:
            self.doc.set_row_heights(self.sheet, self._target_rows(), int(round(val * 96 / 72)))
            self._done()

    def col_width_fn(self) -> None:
        c = self.grid.sel.active[1]
        chars = max(0.0, (self.sheet.col_width(c) - 5) / 7)
        val, ok = QInputDialog.getDouble(self.win, "Column Width", "Column width (characters):", round(chars, 2),
                                         0, 255, 2)
        if ok:
            self.doc.set_col_widths(self.sheet, self._target_cols(), int(round(val * 7 + 5)) if val else 0)
            self._done()

    def autofit_rows_fn(self) -> None:
        self.doc.set_row_heights(self.sheet, self._target_rows(), None)
        self._done()

    def autofit_cols_fn(self) -> None:
        self.grid.autofit_columns(self._target_cols())
        self._done()

    def hide(self, axis: str, hidden: bool) -> None:
        if not self._commit_pending_edit():
            return
        idx = self._target_rows() if axis == "row" else self._target_cols()
        if not hidden:
            # unhiding a selection that spans hidden rows/cols
            pool = self.sheet.hidden_rows if axis == "row" else self.sheet.hidden_cols
            lo, hi = (self._rows() if axis == "row" else self._cols())
            idx = [i for i in pool if lo <= i <= hi] or [i for i in pool if lo - 1 <= i <= hi + 1]
        self.doc.set_hidden(self.sheet, axis, idx, hidden)
        self._done()

    def edit_note_fn(self) -> None:
        r, c = self.grid.sel.active
        cell = self.sheet.get(r, c)
        text, ok = QInputDialog.getMultiLineText(self.win, "Note", f"Note for {cell_name(r, c)}:",
                                                 cell.note if cell and cell.note else "")
        if ok:
            self.doc.set_note(self.sheet, r, c, text.strip() or None)
            self._done()

    # ------------------------------------------------------------------ context menus
    def context_menu(self, area: str) -> QMenu:
        w = self.win
        m = QMenu(w)
        m.addAction(w.act_cut)
        m.addAction(w.act_copy)
        m.addAction(w.act_paste)
        paste_special = m.addMenu("Paste Special")
        for a in (self.paste_values, self.paste_formulas, self.paste_formats):
            paste_special.addAction(a)
        m.addSeparator()
        if area == "colhdr":
            m.addAction(self.insert_cols)
            m.addAction(self.delete_cols)
            m.addAction(self.clear_contents)
            m.addSeparator()
            m.addAction(self.col_width)
            m.addAction(self.autofit_cols)
            m.addAction(self.hide_cols)
            m.addAction(self.unhide_cols)
        elif area == "rowhdr":
            m.addAction(self.insert_rows)
            m.addAction(self.delete_rows)
            m.addAction(self.clear_contents)
            m.addSeparator()
            m.addAction(self.row_height)
            m.addAction(self.autofit_rows)
            m.addAction(self.hide_rows)
            m.addAction(self.unhide_rows)
        else:
            ins = m.addMenu("Insert")
            ins.addAction(self.insert_rows)
            ins.addAction(self.insert_cols)
            dele = m.addMenu("Delete")
            dele.addAction(self.delete_rows)
            dele.addAction(self.delete_cols)
            m.addAction(self.clear_contents)
            m.addSeparator()
            srt = m.addMenu("Sort")
            srt.addAction(self.sort_az)
            srt.addAction(self.sort_za)
            m.addSeparator()
            m.addAction(self.edit_note)
            cell = self.sheet.get(*self.grid.sel.active)
            if cell is not None and cell.note:
                m.addAction(self.delete_note)
        return m

    def show_context_menu(self, pos, area: str) -> None:
        if self.grid.editing:
            return
        self.context_menu(area).exec(pos)

