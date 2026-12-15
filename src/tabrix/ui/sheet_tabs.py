"""Worksheet tab strip with add / rename / delete / move."""
from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QFrame, QHBoxLayout, QMenu, QTabBar, QToolButton, QWidget

from .icons import icon, set_button_icon


class SheetTabs(QFrame):
    currentChanged = Signal(int)
    addRequested = Signal()
    renameRequested = Signal(int)
    deleteRequested = Signal(int)
    duplicateRequested = Signal(int)
    moved = Signal(int, int)          # from, to
    tabColorRequested = Signal(int)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("SheetBar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 0, 4, 0)
        lay.setSpacing(2)
        self.tabs = QTabBar()
        self.tabs.setObjectName("SheetTabs")
        self.tabs.setMovable(True)
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setElideMode(Qt.ElideNone)
        self.tabs.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tabs.customContextMenuRequested.connect(self._menu)
        self.tabs.tabBarDoubleClicked.connect(lambda i: i >= 0 and self.renameRequested.emit(i))
        self.tabs.currentChanged.connect(self._current)
        self.tabs.tabMoved.connect(self.moved.emit)
        self.add_btn = QToolButton()
        set_button_icon(self.add_btn, "plus")
        self.add_btn.setToolTip("New sheet (Shift+F11)")
        self.add_btn.clicked.connect(self.addRequested.emit)
        lay.addWidget(self.tabs, 0)
        lay.addWidget(self.add_btn)
        lay.addStretch(1)
        self._suppress = False

    def _current(self, i: int) -> None:
        if not self._suppress and i >= 0:
            self.currentChanged.emit(i)

    def set_sheets(self, names: list[str], current: int, colors: list[str | None] | None = None) -> None:
        self._suppress = True
        while self.tabs.count():
            self.tabs.removeTab(0)
        for i, n in enumerate(names):
            self.tabs.addTab(n)
            if colors and colors[i]:
                self.tabs.setTabTextColor(i, QColor(colors[i]))
        self.tabs.setCurrentIndex(current)
        self._suppress = False

    def _menu(self, pos: QPoint) -> None:
        i = self.tabs.tabAt(pos)
        if i < 0:
            return
        m = QMenu(self)
        m.addAction(icon("square-plus"), "Insert Sheet", self.addRequested.emit)
        m.addAction(icon("trash-2"), "Delete", lambda: self.deleteRequested.emit(i))
        m.addAction(icon("square-pen"), "Rename", lambda: self.renameRequested.emit(i))
        m.addAction(icon("copy"), "Duplicate", lambda: self.duplicateRequested.emit(i))
        m.addSeparator()
        m.addAction(icon("paint-bucket"), "Tab Color…", lambda: self.tabColorRequested.emit(i))
        m.exec(self.tabs.mapToGlobal(pos))
