"""Excel-style ribbon: a tab row over a page of captioned groups."""
from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QColorDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QMenu,
                               QPushButton, QSizePolicy, QStackedWidget, QToolButton, QVBoxLayout, QWidget,
                               QWidgetAction)

from ..icons import icon

LARGE_ICON = QSize(28, 28)
SMALL_ICON = QSize(16, 16)
GROUP_HEIGHT = 78


class RibbonGroup(QWidget):
    """A captioned block of controls. Controls are laid out in columns of up to 3 rows."""

    def __init__(self, title: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_StyledBackground)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 2)
        outer.setSpacing(0)
        self.body = QHBoxLayout()
        self.body.setSpacing(2)
        self.body.setContentsMargins(0, 0, 0, 0)
        outer.addLayout(self.body, 1)
        cap = QLabel(title)
        cap.setObjectName("RibbonGroupTitle")
        cap.setAlignment(Qt.AlignCenter)
        outer.addWidget(cap)
        self.setFixedHeight(GROUP_HEIGHT + 18)
        self._column: Optional[QVBoxLayout] = None
        self._rows_in_column = 0

    def add_large(self, widget: QWidget) -> QWidget:
        self._column = None
        self.body.addWidget(widget)
        return widget

    def add_small(self, widget: QWidget, rows: int = 3) -> QWidget:
        if self._column is None or self._rows_in_column >= rows:
            if self._column is not None:
                self._column.addStretch(1)   # keep the previous column top-aligned
            col = QVBoxLayout()
            col.setSpacing(1)
            col.setContentsMargins(0, 0, 0, 0)
            self.body.addLayout(col)
            self._column = col
            self._rows_in_column = 0
        self._column.addWidget(widget)
        self._rows_in_column += 1
        return widget

    def add_row(self, widgets: list[QWidget], rows: int = 3) -> QWidget:
        """A horizontal strip of small controls occupying one row of the current column."""
        strip = QWidget()
        lay = QHBoxLayout(strip)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(1)
        for w in widgets:
            lay.addWidget(w)
        lay.addStretch(1)
        return self.add_small(strip, rows)

    def end_column(self) -> None:
        if self._column is not None:
            self._column.addStretch(1)
        self._column = None


class RibbonPage(QWidget):
    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(4, 2, 4, 2)
        self.lay.setSpacing(0)
        self.lay.addStretch(1)

    def add_group(self, title: str) -> RibbonGroup:
        if self.lay.count() > 1:
            sep = QFrame()
            sep.setObjectName("RibbonSeparator")
            sep.setFixedWidth(1)
            sep.setFixedHeight(GROUP_HEIGHT)
            self.lay.insertWidget(self.lay.count() - 1, sep)
        g = RibbonGroup(title)
        self.lay.insertWidget(self.lay.count() - 1, g)
        return g


class RibbonBar(QWidget):
    fileRequested = Signal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.tab_row = QWidget()
        self.tab_row.setObjectName("RibbonTabs")
        self.tab_row.setAttribute(Qt.WA_StyledBackground)
        tr = QHBoxLayout(self.tab_row)
        tr.setContentsMargins(2, 0, 6, 0)
        tr.setSpacing(0)
        self.file_btn = QPushButton("File")
        self.file_btn.setObjectName("FileTab")
        self.file_btn.setCursor(Qt.PointingHandCursor)
        self.file_btn.clicked.connect(self.fileRequested.emit)
        tr.addWidget(self.file_btn)
        self._tabs_layout = tr
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        tr.addStretch(1)
        self.right_area = QHBoxLayout()
        self.right_area.setSpacing(2)
        tr.addLayout(self.right_area)
        self.collapse_btn = QToolButton()
        self.collapse_btn.setAutoRaise(True)
        self.collapse_btn.setProperty("tabrixIcon", "chevron-down")
        self.collapse_btn.setIcon(icon("chevron-down"))
        self.collapse_btn.setToolTip("Collapse the Ribbon (Ctrl+F1)")
        self.collapse_btn.clicked.connect(lambda: self.set_collapsed(not self.collapsed))
        tr.addWidget(self.collapse_btn)
        lay.addWidget(self.tab_row)
        self.stack = QStackedWidget()
        self.stack.setObjectName("RibbonBody")
        self.stack.setAttribute(Qt.WA_StyledBackground)
        self.stack.setFixedHeight(GROUP_HEIGHT + 26)
        lay.addWidget(self.stack)
        self.collapsed = False
        self.pages: dict[str, RibbonPage] = {}

    def add_page(self, title: str) -> RibbonPage:
        btn = QPushButton(title)
        btn.setCheckable(True)
        btn.setCursor(Qt.PointingHandCursor)
        self._group.addButton(btn)
        self._tabs_layout.insertWidget(self._tabs_layout.count() - 3, btn)
        page = RibbonPage()
        idx = self.stack.addWidget(page)
        btn.clicked.connect(lambda _=False, i=idx: self._select(i))
        if idx == 0:
            btn.setChecked(True)
        self.pages[title] = page
        return page

    def _select(self, i: int) -> None:
        self.stack.setCurrentIndex(i)
        if self.collapsed:
            self.set_collapsed(False)

    def show_page(self, title: str) -> None:
        for b in self._group.buttons():
            if b.text() == title:
                b.click()

    def set_collapsed(self, collapsed: bool) -> None:
        self.collapsed = collapsed
        self.stack.setVisible(not collapsed)
        self.collapse_btn.setToolTip("Expand the Ribbon (Ctrl+F1)" if collapsed else "Collapse the Ribbon (Ctrl+F1)")


# --------------------------------------------------------------------------- buttons

class LabeledToolButton(QToolButton):
    """A tool button that keeps its own caption even when its action changes (enabled/checked/text)."""

    label: Optional[str] = None

    def actionEvent(self, e) -> None:
        super().actionEvent(e)
        if self.label is not None and self.text() != self.label:
            self.setText(self.label)


def _two_lines(text: str) -> str:
    """Excel-style two-line caption for long large-button labels."""
    if len(text) <= 9 or " " not in text:
        return text
    words = text.split(" ")
    best = min(range(1, len(words)), key=lambda i: abs(len(" ".join(words[:i])) - len(" ".join(words[i:]))))
    return " ".join(words[:best]) + "\n" + " ".join(words[best:])


def large_button(action: QAction, text: Optional[str] = None, menu: Optional[QMenu] = None) -> QToolButton:
    b = LabeledToolButton()
    b.setDefaultAction(action)
    b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
    b.setIconSize(LARGE_ICON)
    b.setMinimumWidth(52)
    b.setMaximumWidth(86)
    b.setFixedHeight(GROUP_HEIGHT - 2)
    b.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
    b.label = _two_lines((text or action.text()).replace("…", "").replace("&", "&&"))
    b.setText(b.label)
    if menu is not None:
        b.setMenu(menu)
        b.setPopupMode(QToolButton.MenuButtonPopup if action.isCheckable() or action.data() == "split"
                       else QToolButton.InstantPopup)
    return b


def small_button(action: QAction, show_text: bool = False, menu: Optional[QMenu] = None,
                 split: bool = False) -> QToolButton:
    b = QToolButton()
    b.setDefaultAction(action)
    b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon if show_text else Qt.ToolButtonIconOnly)
    b.setIconSize(SMALL_ICON)
    b.setFixedHeight(24)
    if menu is not None:
        b.setMenu(menu)
        b.setPopupMode(QToolButton.MenuButtonPopup if split else QToolButton.InstantPopup)
    return b


def menu_button(text: str, icon_name: str, menu: QMenu, large: bool = False) -> QToolButton:
    b = QToolButton()
    text = text.replace("&", "&&")
    b.setText(_two_lines(text) if large else text)
    b.setProperty("tabrixIcon", icon_name)
    b.setIcon(icon(icon_name))
    b.setMenu(menu)
    b.setPopupMode(QToolButton.InstantPopup)
    if large:
        b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        b.setIconSize(LARGE_ICON)
        b.setMinimumWidth(52)
        b.setFixedHeight(GROUP_HEIGHT - 2)
    else:
        b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        b.setIconSize(SMALL_ICON)
        b.setFixedHeight(24)
    return b


# --------------------------------------------------------------------------- colour palette

THEME_COLORS = [
    ["#FFFFFF", "#000000", "#E7E6E6", "#44546A", "#4472C4", "#ED7D31", "#A5A5A5", "#FFC000", "#5B9BD5", "#70AD47"],
    ["#F2F2F2", "#7F7F7F", "#D0CECE", "#D6DCE4", "#D9E2F3", "#FBE5D5", "#EDEDED", "#FFF2CC", "#DEEBF6", "#E2EFD9"],
    ["#D8D8D8", "#595959", "#AEABAB", "#ADB9CA", "#B4C6E7", "#F7CBAC", "#DBDBDB", "#FEE599", "#BDD7EE", "#C5E0B3"],
    ["#BFBFBF", "#3F3F3F", "#757070", "#8496B0", "#8EAADB", "#F4B183", "#C9C9C9", "#FFD965", "#9CC3E5", "#A8D08D"],
    ["#A5A5A5", "#262626", "#3A3838", "#323F4F", "#2F5496", "#C55A11", "#7B7B7B", "#BF9000", "#2E75B5", "#538135"],
]
STANDARD_COLORS = ["#C00000", "#FF0000", "#FFC000", "#FFFF00", "#92D050", "#00B050", "#00B0F0", "#0070C0",
                   "#002060", "#7030A0"]


class ColorMenu(QMenu):
    """Palette popup used by Fill Color and Font Color."""
    colorChosen = Signal(object)  # "#RRGGBB" or None (automatic / no fill)

    def __init__(self, none_label: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        holder = QWidget()
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(4)
        none_btn = QPushButton(none_label)
        none_btn.setFlat(True)
        none_btn.clicked.connect(lambda: self._pick(None))
        lay.addWidget(none_btn)
        lay.addWidget(QLabel("Theme Colors"))
        grid = QGridLayout()
        grid.setSpacing(2)
        for r, row in enumerate(THEME_COLORS):
            for c, col in enumerate(row):
                grid.addWidget(self._swatch(col), r, c)
        lay.addLayout(grid)
        lay.addWidget(QLabel("Standard Colors"))
        std = QHBoxLayout()
        std.setSpacing(2)
        for col in STANDARD_COLORS:
            std.addWidget(self._swatch(col))
        lay.addLayout(std)
        more = QPushButton("More Colors…")
        more.setFlat(True)
        more.clicked.connect(self._more)
        lay.addWidget(more)
        wa = QWidgetAction(self)
        wa.setDefaultWidget(holder)
        self.addAction(wa)

    def _swatch(self, color: str) -> QToolButton:
        b = QToolButton()
        b.setFixedSize(18, 18)
        b.setToolTip(color)
        b.setStyleSheet(f"QToolButton {{ background: {color}; border: 1px solid #9A9A9A; border-radius: 0; }}"
                        f"QToolButton:hover {{ border: 2px solid #E8A33D; }}")
        b.clicked.connect(lambda _=False, c=color: self._pick(c))
        return b

    def _pick(self, color: Optional[str]) -> None:
        self.hide()
        self.colorChosen.emit(color)

    def _more(self) -> None:
        self.hide()
        col = QColorDialog.getColor(QColor("#FFFFFF"), self.parentWidget(), "Colors")
        if col.isValid():
            self.colorChosen.emit(col.name().upper())


def color_bar_icon(base: QIcon, color: Optional[str], size: int = 16) -> QIcon:
    """Icon with a colour strip underneath (Fill Color / Font Color buttons)."""
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(2.0)
    p = QPainter(pm)
    base.paint(p, 0, 0, size, size - 3)
    if color:
        p.fillRect(1, size - 3, size - 2, 3, QColor(color))
    else:
        p.setPen(QColor("#9A9A9A"))
        p.drawRect(1, size - 3, size - 3, 2)
    p.end()
    return QIcon(pm)


def themed_action(parent, text: str, icon_name: Optional[str], slot: Callable, shortcut: Optional[str] = None,
                  checkable: bool = False, tip: str = "") -> QAction:
    act = QAction(icon(icon_name) if icon_name else QIcon(), text, parent)
    act._icon_name = icon_name
    if shortcut:
        from PySide6.QtGui import QKeySequence
        act.setShortcut(QKeySequence(shortcut))
        act.setShortcutContext(Qt.WindowShortcut)
    act.setCheckable(checkable)
    sc = f" ({shortcut})" if shortcut else ""
    act.setToolTip(tip + sc if tip else text + sc)
    act.triggered.connect(slot)
    return act
