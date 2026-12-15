"""Format Cells dialog (Ctrl+1): Number, Alignment, Font, Border and Fill pages.

Only the properties the user actually changed are applied, so formatting a
mixed selection does not overwrite unrelated attributes of each cell.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFontComboBox, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QPushButton, QSpinBox, QTabWidget, QVBoxLayout, QWidget)

from tabrix.engine.numfmt import format_value
from tabrix.engine.style import BORDER_STYLES, BorderSide, CellStyle

if TYPE_CHECKING:
    from ..main_window import MainWindow

CURRENCY_SYMBOLS = ["$", "€", "£", "¥", "₹", "None"]
DATE_FORMATS = ["m/d/yyyy", "dddd, mmmm d, yyyy", "yyyy-mm-dd", "d-mmm-yy", "d-mmm", "mmm-yy", "mmmm d, yyyy",
                "dd/mm/yyyy", "m/d/yyyy h:mm"]
TIME_FORMATS = ["h:mm:ss AM/PM", "h:mm AM/PM", "h:mm:ss", "h:mm", "mm:ss", "[h]:mm:ss"]
CATEGORIES = ["General", "Number", "Currency", "Accounting", "Date", "Time", "Percentage", "Fraction",
              "Scientific", "Text", "Custom"]


def _decimals_code(base: str, decimals: int) -> str:
    return base + ("." + "0" * decimals if decimals > 0 else "")


def build_number_format(category: str, decimals: int = 2, thousands: bool = True, symbol: str = "$",
                        date_code: str = "m/d/yyyy", custom: str = "General") -> str:
    """Compose an Excel number format code from the dialog's choices (pure function, unit-tested)."""
    sym = "" if symbol == "None" else (symbol if symbol == "$" else f'"{symbol}"')
    if category == "General":
        return "General"
    if category == "Number":
        return _decimals_code("#,##0" if thousands else "0", decimals)
    if category == "Currency":
        return sym + _decimals_code("#,##0", decimals)
    if category == "Accounting":
        num = _decimals_code("#,##0", decimals)
        s = sym or ""
        dash = '"-"' + ("?" * decimals)
        return f'_({s}* {num}_);_({s}* ({num});_({s}* {dash}_);_(@_)'
    if category in ("Date", "Time"):
        return date_code
    if category == "Percentage":
        return _decimals_code("0", decimals) + "%"
    if category == "Fraction":
        return "# ?/?" if decimals <= 1 else "# ??/??"
    if category == "Scientific":
        return _decimals_code("0", decimals) + "E+00"
    if category == "Text":
        return "@"
    return custom or "General"


class ColorButton(QPushButton):
    def __init__(self, color: Optional[str], none_text: str):
        super().__init__()
        self.none_text = none_text
        self.color = color
        self.clicked.connect(self._pick)
        self._paint()

    def _pick(self) -> None:
        col = QColorDialog.getColor(QColor(self.color or "#FFFFFF"), self, "Choose Color")
        if col.isValid():
            self.color = col.name().upper()
            self._paint()

    def set_color(self, color: Optional[str]) -> None:
        self.color = color
        self._paint()

    def _paint(self) -> None:
        if self.color:
            fg = "#000000" if QColor(self.color).lightness() > 140 else "#FFFFFF"
            self.setText(self.color)
            self.setStyleSheet(f"QPushButton {{ background: {self.color}; color: {fg}; }}")
        else:
            self.setText(self.none_text)
            self.setStyleSheet("")


class FormatCellsDialog(QDialog):
    def __init__(self, win: "MainWindow", page: str = "Number"):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Format Cells")
        self.setMinimumSize(560, 440)
        cell = win.current_sheet.get(*win.grid.sel.active)
        self.style0: CellStyle = cell.style if cell else CellStyle()
        self.sample_value: Any = cell.value if cell else None
        wb = win.doc.wb
        self.default_family, self.default_size = wb.default_font_family, wb.default_font_size
        lay = QVBoxLayout(self)
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs)
        self._build_number()
        self._build_alignment()
        self._build_font()
        self._build_border()
        self._build_fill()
        for i in range(self.tabs.count()):
            if self.tabs.tabText(i) == page:
                self.tabs.setCurrentIndex(i)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    # ------------------------------------------------------------------ Number
    def _build_number(self) -> None:
        w = QWidget()
        h = QHBoxLayout(w)
        self.cat_list = QListWidget()
        self.cat_list.addItems(CATEGORIES)
        self.cat_list.setFixedWidth(130)
        h.addWidget(self.cat_list)
        right = QVBoxLayout()
        self.sample = QLabel("")
        self.sample.setObjectName("Card")
        self.sample.setMinimumHeight(28)
        right.addWidget(QLabel("Sample"))
        right.addWidget(self.sample)
        form = QFormLayout()
        self.decimals = QSpinBox()
        self.decimals.setRange(0, 15)
        self.decimals.setValue(2)
        self.thousands = QCheckBox("Use 1000 Separator (,)")
        self.thousands.setChecked(True)
        self.symbol = QComboBox()
        self.symbol.addItems(CURRENCY_SYMBOLS)
        self.type_list = QListWidget()
        self.custom = QLineEdit(self.style0.number_format)
        form.addRow("Decimal places:", self.decimals)
        form.addRow("", self.thousands)
        form.addRow("Symbol:", self.symbol)
        form.addRow("Type:", self.type_list)
        form.addRow("Format code:", self.custom)
        right.addLayout(form)
        self.num_hint = QLabel("")
        self.num_hint.setObjectName("Muted")
        self.num_hint.setWordWrap(True)
        right.addWidget(self.num_hint)
        right.addStretch(1)
        h.addLayout(right, 1)
        self.tabs.addTab(w, "Number")
        self._form = form
        self.cat_list.currentTextChanged.connect(self._category_changed)
        for sig in (self.decimals.valueChanged, self.thousands.toggled, self.symbol.currentIndexChanged,
                    self.type_list.currentRowChanged):
            sig.connect(self._update_code)
        self.custom.textEdited.connect(self._update_sample)
        self.cat_list.setCurrentRow(self._guess_category(self.style0.number_format))
        self.custom.setText(self.style0.number_format)
        self._update_sample()
        self._number_touched = False
        self.custom.textEdited.connect(lambda _t: setattr(self, "_number_touched", True))

    @staticmethod
    def _guess_category(code: str) -> int:
        if code == "General":
            return 0
        if code == "@":
            return CATEGORIES.index("Text")
        if code.endswith("%"):
            return CATEGORIES.index("Percentage")
        if "E+" in code:
            return CATEGORIES.index("Scientific")
        if code.startswith("_("):
            return CATEGORIES.index("Accounting")
        if code in DATE_FORMATS:
            return CATEGORIES.index("Date")
        if code in TIME_FORMATS:
            return CATEGORIES.index("Time")
        return CATEGORIES.index("Custom")

    def _set_row_visible(self, widget: QWidget, visible: bool) -> None:
        self._form.setRowVisible(widget, visible)

    def _category_changed(self, cat: str) -> None:
        self._number_touched = True
        self._set_row_visible(self.decimals, cat in ("Number", "Currency", "Accounting", "Percentage",
                                                     "Scientific"))
        self._set_row_visible(self.thousands, cat == "Number")
        self._set_row_visible(self.symbol, cat in ("Currency", "Accounting"))
        self._set_row_visible(self.type_list, cat in ("Date", "Time", "Custom"))
        self._set_row_visible(self.custom, cat == "Custom")
        self.type_list.blockSignals(True)
        self.type_list.clear()
        if cat == "Date":
            self.type_list.addItems(DATE_FORMATS)
        elif cat == "Time":
            self.type_list.addItems(TIME_FORMATS)
        elif cat == "Custom":
            from tabrix.engine.numfmt import PRESETS
            self.type_list.addItems(list(dict.fromkeys(list(PRESETS.values()) + DATE_FORMATS + TIME_FORMATS)))
        self.type_list.setCurrentRow(0)
        self.type_list.blockSignals(False)
        self.num_hint.setText({
            "General": "General format cells have no specific number format.",
            "Text": "Text format cells are treated as text even when a number is in the cell.",
            "Custom": "Type an Excel number format code, or start from an existing one.",
        }.get(cat, ""))
        self._update_code()

    def _update_code(self) -> None:
        cat = self.cat_list.currentItem().text() if self.cat_list.currentItem() else "General"
        item = self.type_list.currentItem()
        if cat == "Custom":
            if self.sender() is self.type_list and item:
                self.custom.setText(item.text())
        else:
            self.custom.setText(build_number_format(cat, self.decimals.value(), self.thousands.isChecked(),
                                                    self.symbol.currentText(), item.text() if item else "m/d/yyyy"))
        self._update_sample()

    def _update_sample(self) -> None:
        v = self.sample_value
        if v is None or v == "":
            v = 1234.5 if self.cat_list.currentRow() not in (4, 5) else 45292.5
        try:
            self.sample.setText(format_value(v, self.custom.text() or "General").text)
        except Exception:
            self.sample.setText("")

    def number_format(self) -> str:
        return self.custom.text().strip() or "General"

    # ------------------------------------------------------------------ Alignment
    def _build_alignment(self) -> None:
        w = QWidget()
        form = QFormLayout(w)
        self.h_align = QComboBox()
        self.h_align.addItems(["General", "Left", "Center", "Right"])
        self.h_align.setCurrentText(self.style0.h_align.capitalize())
        self.v_align = QComboBox()
        self.v_align.addItems(["Top", "Center", "Bottom"])
        self.v_align.setCurrentText(self.style0.v_align.capitalize())
        self.indent = QSpinBox()
        self.indent.setRange(0, 15)
        self.indent.setValue(self.style0.indent)
        self.wrap = QCheckBox("Wrap text")
        self.wrap.setChecked(self.style0.wrap)
        form.addRow("Horizontal:", self.h_align)
        form.addRow("Vertical:", self.v_align)
        form.addRow("Indent:", self.indent)
        form.addRow("Text control:", self.wrap)
        self.tabs.addTab(w, "Alignment")

    # ------------------------------------------------------------------ Font
    def _build_font(self) -> None:
        w = QWidget()
        form = QFormLayout(w)
        s = self.style0
        self.font_family = QFontComboBox()
        self.font_family.setEditable(True)
        self.font_family.setCurrentText(s.font_family or self.default_family)
        self.font_size = QDoubleSpinBox()
        self.font_size.setRange(1, 409)
        self.font_size.setDecimals(1)
        self.font_size.setValue(s.font_size or self.default_size)
        self.bold = QCheckBox("Bold")
        self.bold.setChecked(s.bold)
        self.italic = QCheckBox("Italic")
        self.italic.setChecked(s.italic)
        self.underline = QCheckBox("Underline")
        self.underline.setChecked(s.underline)
        self.strike = QCheckBox("Strikethrough")
        self.strike.setChecked(s.strike)
        styles = QHBoxLayout()
        for cb in (self.bold, self.italic, self.underline, self.strike):
            styles.addWidget(cb)
        styles.addStretch(1)
        self.font_color = ColorButton(s.color, "Automatic")
        auto = QPushButton("Automatic")
        auto.clicked.connect(lambda: self.font_color.set_color(None))
        row = QHBoxLayout()
        row.addWidget(self.font_color)
        row.addWidget(auto)
        row.addStretch(1)
        form.addRow("Font:", self.font_family)
        form.addRow("Size:", self.font_size)
        form.addRow("Style:", styles)
        form.addRow("Color:", row)
        self.tabs.addTab(w, "Font")

    # ------------------------------------------------------------------ Border
    def _build_border(self) -> None:
        w = QWidget()
        v = QVBoxLayout(w)
        top = QHBoxLayout()
        self.border_style = QComboBox()
        self.border_style.addItems([b.capitalize() for b in BORDER_STYLES])
        self.border_color = ColorButton("#000000", "Automatic")
        top.addWidget(QLabel("Line style:"))
        top.addWidget(self.border_style)
        top.addWidget(QLabel("Color:"))
        top.addWidget(self.border_color)
        top.addStretch(1)
        v.addLayout(top)
        box = QGroupBox("Presets")
        g = QGridLayout(box)
        self.border_choice: Optional[str] = None
        self.border_label = QLabel("No border change")
        self.border_label.setObjectName("Muted")
        for i, (text, kind) in enumerate((("None", "none"), ("Outline", "outside"), ("All", "all"),
                                          ("Top", "top"), ("Bottom", "bottom"), ("Left", "left"),
                                          ("Right", "right"))):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, k=kind, t=text: self._choose_border(k, t))
            g.addWidget(b, i // 4, i % 4)
        v.addWidget(box)
        v.addWidget(self.border_label)
        v.addStretch(1)
        self.tabs.addTab(w, "Border")

    def _choose_border(self, kind: str, text: str) -> None:
        self.border_choice = kind
        self.border_label.setText(f"Will apply: {text}")

    # ------------------------------------------------------------------ Fill
    def _build_fill(self) -> None:
        w = QWidget()
        form = QFormLayout(w)
        self.fill_color = ColorButton(self.style0.fill, "No Color")
        none = QPushButton("No Color")
        none.clicked.connect(lambda: self.fill_color.set_color(None))
        row = QHBoxLayout()
        row.addWidget(self.fill_color)
        row.addWidget(none)
        row.addStretch(1)
        form.addRow("Background color:", row)
        self.tabs.addTab(w, "Fill")

    # ------------------------------------------------------------------ result
    def changes(self) -> dict[str, Any]:
        """Style attributes that differ from the active cell's original style."""
        s = self.style0
        new: dict[str, Any] = {
            "h_align": self.h_align.currentText().lower(),
            "v_align": self.v_align.currentText().lower(),
            "indent": self.indent.value(),
            "wrap": self.wrap.isChecked(),
            "bold": self.bold.isChecked(),
            "italic": self.italic.isChecked(),
            "underline": self.underline.isChecked(),
            "strike": self.strike.isChecked(),
            "color": self.font_color.color,
            "fill": self.fill_color.color,
        }
        fam = self.font_family.currentText().strip()
        if fam and fam != (s.font_family or self.default_family):
            new["font_family"] = fam
        size = self.font_size.value()
        if abs(size - (s.font_size or self.default_size)) > 1e-9:
            new["font_size"] = size
        if self._number_touched and self.number_format() != s.number_format:
            new["number_format"] = self.number_format()
        return {k: v for k, v in new.items() if getattr(s, k) != v}

    def border_side(self) -> BorderSide:
        return BorderSide(self.border_style.currentText().lower(), self.border_color.color or "#000000")

    def apply(self) -> None:
        win = self.win
        doc, sheet = win.doc, win.current_sheet
        ch = self.changes()
        with doc.group("Format Cells"):
            if ch:
                doc.apply_style(sheet, list(win.grid.sel.ranges), label="Format Cells", **ch)
            if self.border_choice:
                for rng in win.grid.sel.ranges:
                    doc.apply_borders(sheet, rng, self.border_choice, self.border_side())
        win.grid.refresh()
        win._on_selection()


def show_format_cells(win: "MainWindow", page: str = "Number") -> None:
    if win.grid.editing and not win.grid.commit_edit(move=(0, 0)):
        return
    dlg = FormatCellsDialog(win, page)
    if dlg.exec() == QDialog.Accepted:
        dlg.apply()
    dlg.deleteLater()

