"""Find and Replace dialog (Ctrl+F / Ctrl+H)."""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QPushButton, QTabBar, QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from tabrix.engine.address import cell_name
from tabrix.engine.document import FormulaSyntaxError
from tabrix.engine.find import FindOptions, find_all, find_next, replace_text, searchable_text
from tabrix.engine.numfmt import format_value

if TYPE_CHECKING:
    from ..main_window import MainWindow


class FindReplaceDialog(QDialog):
    def __init__(self, win: "MainWindow"):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Find and Replace")
        self.setModal(False)
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        self.tabs = QTabBar()
        self.tabs.addTab("Find")
        self.tabs.addTab("Replace")
        self.tabs.currentChanged.connect(self._mode_changed)
        lay.addWidget(self.tabs)

        form = QFormLayout()
        self.find_edit = QLineEdit()
        self.find_edit.setPlaceholderText("Text to find (* and ? are wildcards)")
        self.replace_edit = QLineEdit()
        form.addRow("Find what:", self.find_edit)
        self.replace_label = QLabel("Replace with:")
        form.addRow(self.replace_label, self.replace_edit)
        lay.addLayout(form)

        opts = QHBoxLayout()
        self.within = QComboBox()
        self.within.addItems(["Sheet", "Workbook"])
        self.search_by = QComboBox()
        self.search_by.addItems(["By Rows", "By Columns"])
        self.look_in = QComboBox()
        self.look_in.addItems(["Formulas", "Values"])
        for label, w in (("Within:", self.within), ("Search:", self.search_by), ("Look in:", self.look_in)):
            opts.addWidget(QLabel(label))
            opts.addWidget(w)
        opts.addStretch(1)
        lay.addLayout(opts)
        checks = QHBoxLayout()
        self.match_case = QCheckBox("Match case")
        self.whole_cell = QCheckBox("Match entire cell contents")
        checks.addWidget(self.match_case)
        checks.addWidget(self.whole_cell)
        checks.addStretch(1)
        lay.addLayout(checks)

        btns = QHBoxLayout()
        self.replace_all_btn = QPushButton("Replace All")
        self.replace_btn = QPushButton("Replace")
        self.find_all_btn = QPushButton("Find All")
        self.find_next_btn = QPushButton("Find Next")
        self.find_next_btn.setDefault(True)
        self.find_next_btn.setProperty("primary", True)
        close = QPushButton("Close")
        for b in (self.replace_all_btn, self.replace_btn):
            btns.addWidget(b)
        btns.addStretch(1)
        for b in (self.find_all_btn, self.find_next_btn, close):
            btns.addWidget(b)
        lay.addLayout(btns)
        self.replace_all_btn.clicked.connect(self.replace_all)
        self.replace_btn.clicked.connect(self.replace_one)
        self.find_all_btn.clicked.connect(self.find_all)
        self.find_next_btn.clicked.connect(lambda: self.find_next())
        close.clicked.connect(self.close)

        self.results = QTreeWidget()
        self.results.setHeaderLabels(["Sheet", "Cell", "Value", "Formula"])
        self.results.setRootIsDecorated(False)
        self.results.header().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.results.itemActivated.connect(self._goto_item)
        self.results.itemClicked.connect(self._goto_item)
        self.results.hide()
        lay.addWidget(self.results, 1)
        self.info = QLabel("")
        self.info.setObjectName("Muted")
        lay.addWidget(self.info)
        self._mode_changed(0)

    # ------------------------------------------------------------------ helpers
    def open_mode(self, replace: bool) -> None:
        self.tabs.setCurrentIndex(1 if replace else 0)
        self._mode_changed(self.tabs.currentIndex())
        cell = self.win.current_sheet.get(*self.win.grid.sel.active)
        if not self.find_edit.text() and cell is not None and isinstance(cell.value, str) and len(cell.value) < 60:
            self.find_edit.setText(cell.value)
        self.show()
        self.raise_()
        self.activateWindow()
        self.find_edit.setFocus()
        self.find_edit.selectAll()

    def _mode_changed(self, idx: int) -> None:
        rep = idx == 1
        for w in (self.replace_edit, self.replace_label, self.replace_btn, self.replace_all_btn):
            w.setVisible(rep)

    def options(self) -> FindOptions:
        return FindOptions(self.find_edit.text(), self.match_case.isChecked(), self.whole_cell.isChecked(),
                           "values" if self.look_in.currentIndex() == 1 else "formulas",
                           self.search_by.currentIndex() == 0)

    def _sheets(self):
        wb = self.win.doc.wb
        if self.within.currentIndex() == 0:
            return [self.win.current_sheet]
        i = self.win.sheet_index
        return wb.sheets[i:] + wb.sheets[:i]

    def _not_found(self) -> None:
        self.info.setText(f"TABRIX cannot find what you're searching for: '{self.find_edit.text()}'")

    # ------------------------------------------------------------------ actions
    def find_next(self, backwards: bool = False) -> Optional[tuple[int, int]]:
        opts = self.options()
        if not opts.text:
            return None
        sheets = self._sheets()
        win = self.win
        hit = find_next(sheets[0], opts, win.grid.sel.active, backwards)
        target_sheet = sheets[0]
        if len(sheets) > 1:
            # workbook search: continue into following sheets when the current one wraps around
            local = [h for h in find_all(sheets[0], opts)]
            key = (lambda k: (k[0], k[1])) if opts.by_rows else (lambda k: (k[1], k[0]))
            after = [h for h in local if key(h) > key(win.grid.sel.active)]
            if not after:
                hit = None
                for s in sheets[1:] + sheets[:1]:
                    hits = find_all(s, opts)
                    if hits:
                        hit, target_sheet = hits[0], s
                        break
        if hit is None:
            self._not_found()
            return None
        if target_sheet is not win.current_sheet:
            win.switch_sheet(win.doc.wb.sheets.index(target_sheet))
        win.grid.select_cell(*hit)
        self.info.setText(f"Found at {cell_name(*hit)}")
        return hit

    def find_all(self) -> None:
        opts = self.options()
        self.results.clear()
        total = 0
        for s in self._sheets():
            for r, c in find_all(s, opts):
                cell = s.get(r, c)
                shown = format_value(cell.value, cell.style.number_format).text
                item = QTreeWidgetItem([s.name, cell_name(r, c), shown, cell.formula or ""])
                item.setData(0, Qt.UserRole, (s.id, r, c))
                self.results.addTopLevelItem(item)
                total += 1
        self.results.setVisible(True)
        self.info.setText(f"{total} cell(s) found" if total else "")
        if not total:
            self._not_found()

    def _goto_item(self, item: QTreeWidgetItem) -> None:
        sid, r, c = item.data(0, Qt.UserRole)
        sheet = self.win.doc.wb.sheet_by_id(sid)
        if sheet is None:
            return
        self.win.switch_sheet(self.win.doc.wb.sheets.index(sheet))
        self.win.grid.select_cell(r, c)

    def replace_one(self) -> None:
        opts = self.options()
        if not opts.text:
            return
        win = self.win
        sheet = win.current_sheet
        r, c = win.grid.sel.active
        cell = sheet.get(r, c)
        f_opts = FindOptions(opts.text, opts.match_case, opts.whole_cell, "formulas", opts.by_rows)
        if cell is not None and (r, c) in find_all(sheet, f_opts):
            new = replace_text(searchable_text(cell, "formulas"), f_opts, self.replace_edit.text())
            try:
                win.doc.set_input(sheet, r, c, new)
            except FormulaSyntaxError as exc:
                self.info.setText(f"Not replaced: {exc}")
                return
            win.grid.refresh()
        self.find_next()

    def replace_all(self) -> None:
        opts = self.options()
        if not opts.text:
            return
        win = self.win
        total = 0
        with win.doc.group("Replace All"):
            for s in self._sheets():
                total += win.doc.replace_all(s, opts, self.replace_edit.text())
        win.grid.refresh()
        win._on_selection()
        if total:
            self.info.setText(f"All done. TABRIX made {total} replacement(s).")
        else:
            self._not_found()
