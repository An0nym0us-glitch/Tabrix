"""Name box + formula bar."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLineEdit, QToolButton, QWidget

from .icons import set_button_icon


class _FormulaEdit(QLineEdit):
    committed = Signal(int)   # +1 Enter, -1 Shift+Enter, 0 Ctrl+Enter
    cancelled = Signal()

    def keyPressEvent(self, e: QKeyEvent) -> None:
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):
            mods = e.modifiers()
            self.committed.emit(0 if mods & Qt.ControlModifier else (-1 if mods & Qt.ShiftModifier else 1))
            return
        if e.key() == Qt.Key_Escape:
            self.cancelled.emit()
            return
        super().keyPressEvent(e)


class FormulaBar(QFrame):
    nameBoxEntered = Signal(str)
    textEdited = Signal(str)
    commitRequested = Signal(int)
    cancelRequested = Signal()
    insertFunctionRequested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("FormulaBar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.setSpacing(4)
        self.name_box = QLineEdit()
        self.name_box.setObjectName("NameBox")
        self.name_box.setFixedWidth(110)
        self.name_box.setToolTip("Name Box — type a cell or range (e.g. B7 or A1:C10) and press Enter")
        self.name_box.returnPressed.connect(lambda: self.nameBoxEntered.emit(self.name_box.text().strip()))
        lay.addWidget(self.name_box)

        self.cancel_btn = QToolButton()
        set_button_icon(self.cancel_btn, "x")
        self.cancel_btn.setToolTip("Cancel (Esc)")
        self.cancel_btn.clicked.connect(self.cancelRequested.emit)
        self.enter_btn = QToolButton()
        set_button_icon(self.enter_btn, "circle-check")
        self.enter_btn.setToolTip("Enter")
        self.enter_btn.clicked.connect(lambda: self.commitRequested.emit(0))
        self.fx_btn = QToolButton()
        set_button_icon(self.fx_btn, "square-function")
        self.fx_btn.setToolTip("Insert Function (Shift+F3)")
        self.fx_btn.clicked.connect(self.insertFunctionRequested.emit)
        for b in (self.cancel_btn, self.enter_btn, self.fx_btn):
            lay.addWidget(b)
        self.set_editing(False)

        self.edit = _FormulaEdit()
        self.edit.setObjectName("FormulaEdit")
        self.edit.setPlaceholderText("")
        self.edit.textEdited.connect(self.textEdited.emit)
        self.edit.committed.connect(self.commitRequested.emit)
        self.edit.cancelled.connect(self.cancelRequested.emit)
        lay.addWidget(self.edit, 1)

    def set_editing(self, editing: bool) -> None:
        self.cancel_btn.setEnabled(editing)
        self.enter_btn.setEnabled(editing)

    def show_cell(self, address: str, text: str) -> None:
        if not self.name_box.hasFocus():
            self.name_box.setText(address)
        if not self.edit.hasFocus():
            self.edit.setText(text)
            self.edit.setCursorPosition(0)

    def mirror(self, text: str) -> None:
        if self.edit.text() != text and not self.edit.hasFocus():
            self.edit.setText(text)
