"""Sort, AutoFilter, Remove Duplicates and Insert Function dialogs."""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable, Optional

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QPushButton, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from tabrix.engine.address import CellRange, col_to_letters
from tabrix.engine.formula.functions import REGISTRY, categories
from tabrix.engine.sortfilter import SortKey, display_text, filter_values

if TYPE_CHECKING:
    from tabrix.engine.sheet import Sheet

    from ..main_window import MainWindow


def column_label(sheet: "Sheet", rng: CellRange, c: int, has_header: bool) -> str:
    if has_header:
        t = display_text(sheet, rng.r1, c)
        if t and t != "(Blanks)":
            return t
    return f"Column {col_to_letters(c)}"


# --------------------------------------------------------------------------- sort

class SortDialog(QDialog):
    """Multi-level sort ("Custom Sort")."""

    def __init__(self, win: "MainWindow", rng: CellRange, has_header: bool):
        super().__init__(win)
        self.win, self.rng, self.sheet = win, rng, win.current_sheet
        self.setWindowTitle("Sort")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        add = QPushButton("Add Level")
        delete = QPushButton("Delete Level")
        add.clicked.connect(lambda: self.add_level())
        delete.clicked.connect(self.delete_level)
        top.addWidget(add)
        top.addWidget(delete)
        top.addStretch(1)
        self.header = QCheckBox("My data has headers")
        self.header.setChecked(has_header)
        self.header.toggled.connect(self._relabel)
        top.addWidget(self.header)
        lay.addLayout(top)
        info = QLabel(f"Range: {rng.to_a1()}")
        info.setObjectName("Muted")
        lay.addWidget(info)
        self.levels_box = QVBoxLayout()
        lay.addLayout(self.levels_box)
        lay.addStretch(1)
        self.levels: list[tuple[QWidget, QComboBox, QComboBox]] = []
        self.add_level(win.grid.sel.active[1])
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _columns(self) -> list[str]:
        return [column_label(self.sheet, self.rng, c, self.header.isChecked())
                for c in range(self.rng.c1, self.rng.c2 + 1)]

    def add_level(self, col: Optional[int] = None) -> None:
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(QLabel("Sort by" if not self.levels else "Then by"))
        cols = QComboBox()
        cols.addItems(self._columns())
        if col is not None and self.rng.c1 <= col <= self.rng.c2:
            cols.setCurrentIndex(col - self.rng.c1)
        order = QComboBox()
        order.addItems(["A to Z (Smallest to Largest)", "Z to A (Largest to Smallest)"])
        h.addWidget(cols, 1)
        h.addWidget(order)
        self.levels_box.addWidget(row)
        self.levels.append((row, cols, order))

    def delete_level(self) -> None:
        if len(self.levels) > 1:
            row, _, _ = self.levels.pop()
            row.deleteLater()

    def _relabel(self) -> None:
        names = self._columns()
        for _, cols, _ in self.levels:
            i = cols.currentIndex()
            cols.clear()
            cols.addItems(names)
            cols.setCurrentIndex(i)

    def keys(self) -> list[SortKey]:
        return [SortKey(self.rng.c1 + cols.currentIndex(), order.currentIndex() == 0)
                for _, cols, order in self.levels]

    def apply(self) -> None:
        self.win.doc.sort(self.sheet, self.rng, self.keys(), self.header.isChecked())
        self.win.grid.refresh()
        self.win._on_selection()


# --------------------------------------------------------------------------- filter popup

class FilterPopup(QFrame):
    """The drop-down shown by an AutoFilter button: sort, value checklist, search."""

    def __init__(self, win: "MainWindow", col: int):
        super().__init__(win, Qt.Popup)
        self.win, self.col, self.sheet = win, col, win.current_sheet
        self.setObjectName("Card")
        self.setFrameShape(QFrame.StyledPanel)
        self.setMinimumWidth(240)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        for text, asc in (("Sort A to Z", True), ("Sort Z to A", False)):
            b = QPushButton(text)
            b.setFlat(True)
            b.setStyleSheet("text-align: left; padding: 4px;")
            b.clicked.connect(lambda _=False, a=asc: self._sort(a))
            lay.addWidget(b)
        clear = QPushButton(f'Clear Filter From "{column_label(self.sheet, self.sheet.autofilter, col, True)}"')
        clear.setFlat(True)
        clear.setStyleSheet("text-align: left; padding: 4px;")
        clear.setEnabled(col in self.sheet.filter_criteria)
        clear.clicked.connect(self._clear)
        lay.addWidget(clear)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search")
        self.search.textChanged.connect(self._search)
        lay.addWidget(self.search)
        self.list = QListWidget()
        self.list.setMinimumHeight(180)
        allowed = self.sheet.filter_criteria.get(col)
        self.all_item = QListWidgetItem("(Select All)")
        self.all_item.setFlags(self.all_item.flags() | Qt.ItemIsUserCheckable)
        self.list.addItem(self.all_item)
        for v in filter_values(self.sheet, col):
            it = QListWidgetItem(v)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if allowed is None or v in allowed else Qt.Unchecked)
            self.list.addItem(it)
        self._sync_all()
        self.list.itemChanged.connect(self._item_changed)
        lay.addWidget(self.list)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.close)
        lay.addWidget(bb)

    def value_items(self) -> list[QListWidgetItem]:
        return [self.list.item(i) for i in range(1, self.list.count())]

    def _sync_all(self) -> None:
        self.list.blockSignals(True)
        vals = [i for i in self.value_items() if not i.isHidden()]
        checked = sum(1 for i in vals if i.checkState() == Qt.Checked)
        self.all_item.setCheckState(Qt.Checked if vals and checked == len(vals) else
                                    Qt.Unchecked if checked == 0 else Qt.PartiallyChecked)
        self.list.blockSignals(False)

    def _item_changed(self, item: QListWidgetItem) -> None:
        if item is self.all_item:
            state = Qt.Unchecked if item.checkState() == Qt.Unchecked else Qt.Checked
            self.list.blockSignals(True)
            for i in self.value_items():
                if not i.isHidden():
                    i.setCheckState(state)
            self.list.blockSignals(False)
        self._sync_all()

    def _search(self, text: str) -> None:
        t = text.lower()
        for i in self.value_items():
            match = t in i.text().lower()
            i.setHidden(not match)
            if t:
                i.setCheckState(Qt.Checked if match else Qt.Unchecked)
        self._sync_all()

    def selected_values(self) -> set[str]:
        return {i.text() for i in self.value_items() if i.checkState() == Qt.Checked}

    def _ok(self) -> None:
        vals = self.selected_values()
        allowed = None if len(vals) == len(self.value_items()) else vals
        self.win.doc.apply_filter(self.sheet, self.col, allowed)
        self.close()
        self.win.grid.refresh()
        self.win._on_selection()

    def _clear(self) -> None:
        self.win.doc.apply_filter(self.sheet, self.col, None)
        self.close()
        self.win.grid.refresh()

    def _sort(self, ascending: bool) -> None:
        af = self.sheet.autofilter
        self.win.doc.sort(self.sheet, af, [SortKey(self.col, ascending)], has_header=True)
        self.close()
        self.win.grid.refresh()

    def popup(self, pos: QPoint) -> None:
        self.adjustSize()
        self.move(pos)
        self.show()
        self.search.setFocus()


# --------------------------------------------------------------------------- remove duplicates

class RemoveDuplicatesDialog(QDialog):
    def __init__(self, win: "MainWindow", rng: CellRange, has_header: bool):
        super().__init__(win)
        self.win, self.rng, self.sheet = win, rng, win.current_sheet
        self.setWindowTitle("Remove Duplicates")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("To delete duplicate values, select one or more columns that contain duplicates."))
        self.header = QCheckBox("My data has headers")
        self.header.setChecked(has_header)
        self.header.toggled.connect(self._fill)
        lay.addWidget(self.header)
        self.list = QListWidget()
        lay.addWidget(self.list)
        self._fill()
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _fill(self) -> None:
        self.list.clear()
        for c in range(self.rng.c1, self.rng.c2 + 1):
            it = QListWidgetItem(column_label(self.sheet, self.rng, c, self.header.isChecked()))
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked)
            it.setData(Qt.UserRole, c)
            self.list.addItem(it)

    def columns(self) -> list[int]:
        return [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())
                if self.list.item(i).checkState() == Qt.Checked]


# --------------------------------------------------------------------------- insert function

class InsertFunctionDialog(QDialog):
    def __init__(self, parent: QWidget, on_insert: Callable[[str], None], category: Optional[str] = None):
        super().__init__(parent)
        self.on_insert = on_insert
        self.setWindowTitle("Insert Function")
        self.setMinimumSize(520, 440)
        lay = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search for a function (e.g. average, lookup, date)")
        lay.addWidget(self.search)
        row = QHBoxLayout()
        row.addWidget(QLabel("Category:"))
        self.cat = QComboBox()
        self.cats = categories()
        self.cat.addItem("All")
        self.cat.addItems(sorted(self.cats))
        if category:
            self.cat.setCurrentText(category)
        row.addWidget(self.cat, 1)
        lay.addLayout(row)
        self.list = QTreeWidget()
        self.list.setHeaderHidden(True)
        self.list.setRootIsDecorated(False)
        lay.addWidget(self.list, 1)
        self.signature = QLabel("")
        self.signature.setStyleSheet("font-weight: 600;")
        self.signature.setWordWrap(True)
        self.desc = QLabel("")
        self.desc.setWordWrap(True)
        self.desc.setObjectName("Muted")
        lay.addWidget(self.signature)
        lay.addWidget(self.desc)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.search.textChanged.connect(self._fill)
        self.cat.currentTextChanged.connect(self._fill)
        self.list.currentItemChanged.connect(self._show)
        self.list.itemDoubleClicked.connect(lambda *_: self._ok())
        self._fill()

    def _fill(self) -> None:
        q = self.search.text().strip().lower()
        cat = self.cat.currentText()
        specs = REGISTRY.values() if cat == "All" else self.cats.get(cat, [])
        self.list.clear()
        for spec in sorted(specs, key=lambda s: s.name):
            if q and q not in spec.name.lower() and q not in spec.description.lower():
                continue
            it = QTreeWidgetItem([spec.name])
            it.setData(0, Qt.UserRole, spec.name)
            self.list.addTopLevelItem(it)
        if self.list.topLevelItemCount():
            self.list.setCurrentItem(self.list.topLevelItem(0))
        else:
            self.signature.setText("")
            self.desc.setText("No functions match your search.")

    def _show(self, item: Optional[QTreeWidgetItem], _prev=None) -> None:
        if item is None:
            return
        spec = REGISTRY[item.data(0, Qt.UserRole)]
        self.signature.setText(spec.signature)
        self.desc.setText(spec.description)

    def selected_name(self) -> Optional[str]:
        it = self.list.currentItem()
        return it.data(0, Qt.UserRole) if it else None

    def _ok(self) -> None:
        name = self.selected_name()
        if name:
            self.accept()
            self.on_insert(name)
