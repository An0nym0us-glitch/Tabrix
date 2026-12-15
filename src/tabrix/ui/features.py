"""Window-level features used by the ribbon tabs: dialogs, charts, data tools, view toggles.

Like SheetCommands, every handler here performs a real operation through the
Document API (undoable) or changes a view setting.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog, QMessageBox

from tabrix import APP_NAME
from tabrix.engine.address import CellRange, cell_name
from tabrix.engine.chart import CHART_TYPES, Chart, default_anchor
from tabrix.engine.sortfilter import current_region, guess_has_header
from tabrix.fileio.csv_io import read_csv

from .dialogs.data_dialogs import FilterPopup, InsertFunctionDialog, RemoveDuplicatesDialog, SortDialog
from .dialogs.find_replace import FindReplaceDialog
from .dialogs.format_cells import show_format_cells
from .ribbon.ribbon import themed_action

if TYPE_CHECKING:
    from .main_window import MainWindow

CHART_ICONS = {"column": "chart-column", "bar": "chart-bar", "line": "chart-line", "area": "chart-area",
               "pie": "chart-pie", "scatter": "chart-scatter"}


class Features:
    def __init__(self, win: "MainWindow"):
        self.win = win
        self._find: Optional[FindReplaceDialog] = None
        w = win
        A = lambda *a, **k: self._reg(themed_action(w, *a, **k))  # noqa: E731
        self.find = A("Find…", "search", lambda: self.find_replace(False), "Ctrl+F")
        self.replace = A("Replace…", "text-search", lambda: self.find_replace(True), "Ctrl+H")
        self.goto = A("Go To…", None, self.goto_dialog, "Ctrl+G")
        self.format_cells = A("Format Cells…", "table-2", lambda: show_format_cells(w), "Ctrl+1")
        self.insert_function = A("Insert Function", "square-function", self.insert_function_dialog, "Shift+F3")
        self.custom_sort = A("Custom Sort…", "arrow-down-a-z", self.custom_sort_dialog)
        self.filter = A("Filter", "funnel", self.toggle_filter, "Ctrl+Shift+L", checkable=True)
        self.clear_filter = A("Clear", "funnel-x", self.clear_filters)
        self.reapply = A("Reapply", "refresh-cw", self.reapply_filters)
        self.remove_dups = A("Remove Duplicates", "copy-x", self.remove_duplicates)
        self.import_csv = A("From Text/CSV", "file-input", self.import_csv_dialog)
        self.show_formulas = A("Show Formulas", "square-function", self.toggle_show_formulas, "Ctrl+`",
                               checkable=True)
        self.calc_now = A("Calculate Now", "calculator", self.calculate_now, "F9")
        self.prev_note = A("Previous Note", "chevron-left", lambda: self.goto_note(-1))
        self.next_note = A("Next Note", "chevron-right", lambda: self.goto_note(1))
        self.stats = A("Workbook Statistics", "list-checks", self.workbook_statistics)
        self.gridlines = A("Gridlines", None, self.toggle_gridlines, checkable=True)
        self.headings = A("Headings", None, self.toggle_headings, checkable=True)
        self.formula_bar = A("Formula Bar", None, lambda: self.toggle_bar("formula"), checkable=True)
        self.status_bar = A("Status Bar", None, lambda: self.toggle_bar("status"), checkable=True)
        self.zoom_100 = A("100%", "percent", lambda: w.grid.set_zoom(100))
        self.zoom_sel = A("Zoom to Selection", "maximize", self.zoom_to_selection)
        self.zoom_in = A("Zoom In", "zoom-in", lambda: w.grid.set_zoom(int(w.grid.zoom * 100) + 10), "Ctrl+=")
        self.zoom_out = A("Zoom Out", "zoom-out", lambda: w.grid.set_zoom(int(w.grid.zoom * 100) - 10), "Ctrl+-")
        self.zoom_dialog = A("Zoom…", "zoom-in", self.zoom_custom)
        self.full_screen = A("Full Screen", "maximize", self.toggle_full_screen, "F11", checkable=True)
        self.theme_light = A("Light", "sun", lambda: w.set_theme_setting("light"), checkable=True)
        self.theme_dark = A("Dark", "moon", lambda: w.set_theme_setting("dark"), checkable=True)
        self.theme_system = A("Use System Setting", None, lambda: w.set_theme_setting("system"), checkable=True)
        self.ai_panel = A("TABRIX AI", "sparkles", w.toggle_ai_panel, "Ctrl+Shift+A", checkable=True,
                          tip="Show or hide the TABRIX AI assistant")
        self.settings = A("Settings", "settings", lambda: w.open_settings(), "Ctrl+,")
        self.ai_models = A("AI Models", "sparkles", lambda: w.open_settings("AI Models"))
        self.charts = {kind: A(label, CHART_ICONS[kind], lambda k=kind: self.insert_chart(k),
                               tip=f"Insert a {label} chart of the selected data")
                       for kind, label in CHART_TYPES.items()}
        # Ctrl+- is "Delete" in Excel; keep zoom out on the menu/ribbon only
        self.zoom_out.setShortcut(QKeySequence())
        self.zoom_out.setToolTip("Zoom Out")

    def _reg(self, act):
        self.win.addAction(act)
        return act

    @property
    def grid(self):
        return self.win.grid

    @property
    def sheet(self):
        return self.win.current_sheet

    def _commit(self) -> bool:
        return not self.grid.editing or self.grid.commit_edit(move=(0, 0))

    def _data_range(self) -> Optional[CellRange]:
        """The selection, or the current region around the active cell (Excel's list detection)."""
        rng = self.grid.sel.current
        if rng.area == 1:
            rng = current_region(self.sheet, *self.grid.sel.active)
        rng = self.win.doc._clip_to_data(self.sheet, rng)
        if rng.area <= 1 and self.sheet.get(rng.r1, rng.c1) is None:
            return None
        return rng

    def sync(self) -> None:
        s = self.sheet
        self.filter.setChecked(s.autofilter is not None)
        self.clear_filter.setEnabled(bool(s.filter_criteria))
        self.reapply.setEnabled(s.autofilter is not None)
        self.gridlines.setChecked(s.show_gridlines)
        self.headings.setChecked(self.grid.show_headings)
        self.show_formulas.setChecked(self.grid.show_formulas)
        self.formula_bar.setChecked(self.win.formula_bar.isVisibleTo(self.win))
        self.status_bar.setChecked(self.win.status.isVisibleTo(self.win))
        theme = self.win.config.get("appearance.theme", "light")
        self.theme_light.setChecked(theme == "light")
        self.theme_dark.setChecked(theme == "dark")
        self.theme_system.setChecked(theme == "system")
        self.full_screen.setChecked(self.win.isFullScreen())
        has_notes = any(c.note for c in s.cells.values())
        self.prev_note.setEnabled(has_notes)
        self.next_note.setEnabled(has_notes)

    # ------------------------------------------------------------------ dialogs
    def find_replace(self, replace: bool) -> None:
        if not self._commit():
            return
        if self._find is None:
            self._find = FindReplaceDialog(self.win)
        self._find.open_mode(replace)

    def goto_dialog(self) -> None:
        text, ok = QInputDialog.getText(self.win, "Go To", "Reference (e.g. B12, A1:D20, Sheet2!C5):",
                                        text=cell_name(*self.grid.sel.active))
        if ok and text.strip():
            self.win.goto(text.strip())

    def insert_function_dialog(self, category: Optional[str] = None) -> None:
        dlg = InsertFunctionDialog(self.win, self.insert_function_text, category)
        dlg.exec()
        dlg.deleteLater()

    def insert_function_text(self, name: str) -> None:
        g = self.grid
        if g.editing:
            g.editor.insert(f"{name}(")
            g.editTextChanged.emit(g.editor.text())
        else:
            g.begin_edit(f"={name}(")
        g.editor.setFocus()

    def custom_sort_dialog(self) -> None:
        if not self._commit():
            return
        rng = self._data_range()
        if rng is None or rng.rows < 2:
            QMessageBox.information(self.win, APP_NAME, "Select a cell inside a list of data to sort it.")
            return
        dlg = SortDialog(self.win, rng, guess_has_header(self.sheet, rng))
        if dlg.exec() == QDialog.Accepted:
            dlg.apply()
        dlg.deleteLater()

    def toggle_filter(self) -> None:
        if not self._commit():
            return
        doc, sheet = self.win.doc, self.sheet
        if sheet.autofilter is not None:
            doc.set_autofilter(sheet, None)
        else:
            rng = self._data_range()
            if rng is None:
                QMessageBox.information(self.win, APP_NAME, "Select a cell inside a list of data to filter it.")
                self.filter.setChecked(False)
                return
            doc.set_autofilter(sheet, rng)
        self.win._refresh_all()

    def show_filter_popup(self, col: int, pos) -> None:
        if self.sheet.autofilter is None:
            return
        if getattr(self, "_popup", None) is not None:
            self._popup.deleteLater()
        self._popup = FilterPopup(self.win, col)
        self._popup.popup(pos)

    def clear_filters(self) -> None:
        self.win.doc.clear_filters(self.sheet)
        self.win._refresh_all()

    def reapply_filters(self) -> None:
        s = self.sheet
        if s.autofilter is None:
            return
        with self.win.doc.group("Reapply Filter"):
            for col, allowed in list(s.filter_criteria.items()):
                self.win.doc.apply_filter(s, col, allowed)
        self.win._refresh_all()

    def remove_duplicates(self) -> None:
        if not self._commit():
            return
        rng = self._data_range()
        if rng is None:
            QMessageBox.information(self.win, APP_NAME, "Select a cell inside a list of data first.")
            return
        dlg = RemoveDuplicatesDialog(self.win, rng, guess_has_header(self.sheet, rng))
        accepted = dlg.exec() == QDialog.Accepted
        cols, header = dlg.columns(), dlg.header.isChecked()
        dlg.deleteLater()
        if not accepted or not cols:
            return
        n = self.win.doc.remove_duplicates(self.sheet, rng, cols, header)
        self.win._refresh_all()
        QMessageBox.information(self.win, APP_NAME, f"{n} duplicate value(s) found and removed." if n else
                                "No duplicate values found.")

    def import_csv_dialog(self) -> None:
        start = str(self.win.doc.path.parent) if self.win.doc.path else str(Path.home())
        path, _ = QFileDialog.getOpenFileName(self.win, "Import Text/CSV", start,
                                              "Text files (*.csv *.tsv *.txt *.tab);;All files (*)")
        if path:
            self.import_csv_path(Path(path))

    def import_csv_path(self, path: Path) -> None:
        try:
            wb, warnings = read_csv(path)
        except (OSError, ValueError, UnicodeError) as exc:
            QMessageBox.warning(self.win, APP_NAME, f"The file could not be imported: {exc}")
            return
        src = wb.sheets[0]
        doc = self.win.doc
        with doc.group("Import Text"):
            base = re.sub(r"[\[\]:*?/\\']", "_", path.stem).strip()[:28] or "Data"
            name = base if doc.wb.sheet_by_name(base) is None else doc.wb.unique_sheet_name(base + " ")
            sheet = doc.add_sheet(name=name, index=self.win.sheet_index + 1)
            doc._commit_cells("Import Text", sheet, {k: v.copy() for k, v in src.cells.items()})
        self.win.sheet_index = doc.wb.sheets.index(sheet)
        self.win._refresh_all()
        for w in warnings:
            QMessageBox.information(self.win, APP_NAME, w)

    # ------------------------------------------------------------------ formulas
    def toggle_show_formulas(self) -> None:
        self.grid.show_formulas = not self.grid.show_formulas
        self.grid.refresh()
        self.sync()

    def calculate_now(self) -> None:
        self.win.doc.wb.recalculate_all()
        self.grid.refresh()
        self.win._on_selection()
        self.win.status.message.setText("Calculation complete")

    # ------------------------------------------------------------------ charts
    def insert_chart(self, kind: str) -> None:
        if not self._commit():
            return
        rng = self._data_range()
        if rng is None:
            QMessageBox.information(self.win, APP_NAME, "Select the data you want to chart (for example a table "
                                                        "with labels in the first column and numbers next to them).")
            return
        if rng.area > 100_000:
            QMessageBox.information(self.win, APP_NAME, "That range is too large to chart. Select a smaller range.")
            return
        chart = Chart(kind, rng, anchor=default_anchor(rng))
        self.win.doc.add_chart(self.sheet, chart)
        self.win.chart_layer.sync()
        self.win.chart_layer.focus_chart(chart.id)
        self.win._on_undo_changed()

    # ------------------------------------------------------------------ review
    def goto_note(self, step: int) -> None:
        notes = sorted((r, c) for (r, c), cell in self.sheet.cells.items() if cell.note)
        if not notes:
            return
        cur = self.grid.sel.active
        if step > 0:
            nxt = next((k for k in notes if k > cur), notes[0])
        else:
            nxt = next((k for k in reversed(notes) if k < cur), notes[-1])
        self.grid.select_cell(*nxt)

    def workbook_statistics(self) -> None:
        wb = self.win.doc.wb
        s = self.sheet
        used = s.used_range()
        cells = sum(1 for c in s.cells.values() if c.value is not None or c.formula)
        formulas = sum(1 for c in s.cells.values() if c.formula)
        notes = sum(1 for c in s.cells.values() if c.note)
        all_cells = sum(1 for sh in wb.sheets for c in sh.cells.values() if c.value is not None or c.formula)
        all_formulas = sum(1 for sh in wb.sheets for c in sh.cells.values() if c.formula)
        charts = sum(len(sh.charts) for sh in wb.sheets)
        QMessageBox.information(
            self.win, "Workbook Statistics",
            f"Current sheet: {s.name}\n"
            f"  End of sheet: {cell_name(used.r2, used.c2) if used else 'A1'}\n"
            f"  Cells with data: {cells:,}\n  Formulas: {formulas:,}\n  Notes: {notes:,}\n"
            f"  Charts: {len(s.charts)}\n\n"
            f"Workbook\n  Sheets: {len(wb.sheets)}\n  Cells with data: {all_cells:,}\n"
            f"  Formulas: {all_formulas:,}\n  Charts: {charts}")

    # ------------------------------------------------------------------ view
    def toggle_gridlines(self) -> None:
        s = self.sheet
        self.win.doc.set_sheet_option(s, "Gridlines", show_gridlines=not s.show_gridlines)
        self.grid.refresh()
        self.sync()

    def toggle_headings(self) -> None:
        self.grid.show_headings = not self.grid.show_headings
        self.grid.refresh()
        self.sync()

    def toggle_bar(self, which: str) -> None:
        w = self.win
        bar = w.formula_bar if which == "formula" else w.status
        bar.setVisible(not bar.isVisibleTo(w))
        w.config.set(f"appearance.show_{which}_bar", bar.isVisibleTo(w))
        w.config.save()
        self.sync()

    def zoom_to_selection(self) -> None:
        g = self.grid
        rng = self.win.doc._clip_to_data(self.sheet, g.sel.current)
        w = sum(self.sheet.col_width(c) for c in range(rng.c1, min(rng.c2, rng.c1 + 500) + 1)) or 1
        h = sum(self.sheet.row_height(r) for r in range(rng.r1, min(rng.r2, rng.r1 + 2000) + 1)) or 1
        vw = g.viewport().width() - g.header_w - 8
        vh = g.viewport().height() - g.header_h - 8
        g.set_zoom(int(max(10, min(400, 100 * min(vw / w, vh / h)))))
        g.top_row, g.left_col = rng.r1, rng.c1
        g.refresh()

    def zoom_custom(self) -> None:
        val, ok = QInputDialog.getInt(self.win, "Zoom", "Magnification (%):", int(round(self.grid.zoom * 100)),
                                      10, 400, 10)
        if ok:
            self.grid.set_zoom(val)

    def toggle_full_screen(self) -> None:
        w = self.win
        w.showNormal() if w.isFullScreen() else w.showFullScreen()
        self.sync()
