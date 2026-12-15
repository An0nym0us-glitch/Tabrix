"""Settings window: General, Appearance, Spreadsheet, AI Models, About TABRIX.

Changes take effect immediately and are saved to config/settings.json.
"""
from __future__ import annotations

import platform
from typing import TYPE_CHECKING

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QFontComboBox, QFormLayout, QHBoxLayout,
                               QLabel, QListWidget, QPushButton, QRadioButton, QScrollArea, QSpinBox, QStackedWidget,
                               QVBoxLayout, QWidget)

from tabrix import APP_NAME, APP_TAGLINE, __version__

from ..icons import logo_pixmap
from .ai_models_page import AIModelsPage
from .common import card, heading, open_folder, page

if TYPE_CHECKING:
    from tabrix.app import AppContext

PAGES = ["General", "Appearance", "Spreadsheet", "AI Models", "About TABRIX"]


class SettingsDialog(QDialog):
    settingChanged = Signal(str)     # dotted config key
    modelsChanged = Signal()

    def __init__(self, ctx: "AppContext", parent=None, start_page: str = "General"):
        super().__init__(parent)
        self.ctx = ctx
        self.config = ctx.config
        self.setWindowTitle(f"{APP_NAME} Settings")
        self.setMinimumSize(860, 600)
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.nav = QListWidget()
        self.nav.setObjectName("SettingsNav")
        self.nav.setFixedWidth(190)
        self.nav.addItems(PAGES)
        for i in range(self.nav.count()):
            self.nav.item(i).setSizeHint(QSize(160, 36))
        root.addWidget(self.nav)
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        right.addWidget(self.stack, 1)
        foot = QHBoxLayout()
        foot.setContentsMargins(16, 8, 16, 12)
        note = QLabel("Changes are applied immediately.")
        note.setObjectName("Muted")
        foot.addWidget(note)
        foot.addStretch(1)
        close = QPushButton("Close")
        close.setProperty("primary", True)
        close.clicked.connect(self.accept)
        foot.addWidget(close)
        right.addLayout(foot)
        root.addLayout(right, 1)

        self.stack.addWidget(self._scroll(self._general()))
        self.stack.addWidget(self._scroll(self._appearance()))
        self.stack.addWidget(self._scroll(self._spreadsheet()))
        self.ai_page = AIModelsPage(ctx, self)
        self.ai_page.modelsChanged.connect(self.modelsChanged.emit)
        self.ai_page.settingChanged.connect(self.settingChanged.emit)
        self.stack.addWidget(self._scroll(self.ai_page))
        self.stack.addWidget(self._scroll(self._about()))
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.show_page(start_page)

    def show_page(self, name: str) -> None:
        self.nav.setCurrentRow(PAGES.index(name) if name in PAGES else 0)

    @staticmethod
    def _scroll(w: QWidget) -> QScrollArea:
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setFrameShape(QScrollArea.NoFrame)
        sa.setWidget(w)
        return sa

    def _set(self, key: str, value) -> None:
        self.config.set(key, value)
        self.config.save()
        self.settingChanged.emit(key)

    def _check(self, text: str, key: str) -> QCheckBox:
        cb = QCheckBox(text)
        cb.setChecked(bool(self.config.get(key)))
        cb.toggled.connect(lambda v: self._set(key, bool(v)))
        return cb

    # ------------------------------------------------------------------ pages
    def _general(self) -> QWidget:
        w, lay = page("General", "Startup, files and where TABRIX keeps its data.")
        c, cl = card()
        cl.addWidget(heading("Files"))
        cl.addWidget(self._check("Ask to save changes when closing", "general.confirm_on_close"))
        cl.addWidget(self._check("Restore window size and position on startup", "general.restore_window_geometry"))
        row = QHBoxLayout()
        row.addWidget(QLabel("Number of recent files to show:"))
        spin = QSpinBox()
        spin.setRange(0, 50)
        spin.setValue(int(self.config.get("general.max_recent_files", 10)))
        spin.valueChanged.connect(lambda v: self._set("general.max_recent_files", int(v)))
        row.addWidget(spin)
        clear = QPushButton("Clear Recent Files")
        clear.clicked.connect(lambda: self._set("general.recent_files", []))
        row.addWidget(clear)
        row.addStretch(1)
        cl.addLayout(row)
        lay.addWidget(c)

        c, cl = card()
        cl.addWidget(heading("Storage"))
        paths = self.ctx.paths
        mode = "Portable mode: data is stored next to the application." if paths.portable else \
            "Data is stored in your user profile."
        cl.addWidget(QLabel(mode))
        form = QFormLayout()
        for label, path in (("Settings:", paths.config_dir), ("Data:", paths.data_dir), ("Logs:", paths.logs_dir)):
            r = QHBoxLayout()
            lab = QLabel(str(path))
            lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lab.setWordWrap(True)
            r.addWidget(lab, 1)
            b = QPushButton("Open")
            b.clicked.connect(lambda _=False, p=path: open_folder(self, p))
            r.addWidget(b)
            form.addRow(label, r)
        cl.addLayout(form)
        lay.addWidget(c)
        lay.addStretch(1)
        return w

    def _appearance(self) -> QWidget:
        w, lay = page("Appearance", "Choose how TABRIX looks.")
        c, cl = card()
        cl.addWidget(heading("Theme"))
        grp = QButtonGroup(self)
        current = self.config.get("appearance.theme", "light")
        for value, text in (("light", "Light"), ("dark", "Dark"), ("system", "Use system setting")):
            rb = QRadioButton(text)
            rb.setChecked(current == value)
            rb.toggled.connect(lambda on, v=value: on and self._set("appearance.theme", v))
            grp.addButton(rb)
            cl.addWidget(rb)
        lay.addWidget(c)
        c, cl = card()
        cl.addWidget(heading("Window"))
        cl.addWidget(self._check("Show the formula bar", "appearance.show_formula_bar"))
        cl.addWidget(self._check("Show the status bar", "appearance.show_status_bar"))
        cl.addWidget(self._check("Start with the ribbon collapsed", "appearance.ribbon_collapsed"))
        lay.addWidget(c)
        lay.addStretch(1)
        return w

    def _spreadsheet(self) -> QWidget:
        w, lay = page("Spreadsheet", "Defaults for new workbooks and editing behaviour.")
        c, cl = card()
        cl.addWidget(heading("New workbooks"))
        form = QFormLayout()
        font = QFontComboBox()
        font.setEditable(True)
        font.setCurrentText(self.config.get("spreadsheet.default_font_family", "Calibri"))
        font.currentTextChanged.connect(lambda t: t.strip() and self._set("spreadsheet.default_font_family",
                                                                         t.strip()))
        size = QSpinBox()
        size.setRange(6, 72)
        size.setValue(int(self.config.get("spreadsheet.default_font_size", 11)))
        size.valueChanged.connect(lambda v: self._set("spreadsheet.default_font_size", int(v)))
        sheets = QSpinBox()
        sheets.setRange(1, 255)
        sheets.setValue(int(self.config.get("spreadsheet.default_sheet_count", 1)))
        sheets.valueChanged.connect(lambda v: self._set("spreadsheet.default_sheet_count", int(v)))
        zoom = QSpinBox()
        zoom.setRange(10, 400)
        zoom.setSuffix(" %")
        zoom.setValue(int(self.config.get("spreadsheet.default_zoom", 100)))
        zoom.valueChanged.connect(lambda v: self._set("spreadsheet.default_zoom", int(v)))
        form.addRow("Default font:", font)
        form.addRow("Font size:", size)
        form.addRow("Sheets in a new workbook:", sheets)
        form.addRow("Default zoom:", zoom)
        cl.addLayout(form)
        cl.addWidget(self._check("Show gridlines in new sheets", "spreadsheet.show_gridlines"))
        note = QLabel("Font and sheet defaults apply to workbooks created after the change.")
        note.setObjectName("Muted")
        cl.addWidget(note)
        lay.addWidget(c)
        c, cl = card()
        cl.addWidget(heading("Editing"))
        row = QHBoxLayout()
        row.addWidget(QLabel("After pressing Enter, move selection:"))
        enter = QComboBox()
        options = [("down", "Down"), ("right", "Right"), ("none", "Don't move")]
        for v, t in options:
            enter.addItem(t, v)
        enter.setCurrentIndex([v for v, _ in options].index(self.config.get("spreadsheet.enter_moves", "down"))
                              if self.config.get("spreadsheet.enter_moves", "down") in ("down", "right", "none") else 0)
        enter.currentIndexChanged.connect(lambda i: self._set("spreadsheet.enter_moves", enter.itemData(i)))
        row.addWidget(enter)
        row.addStretch(1)
        cl.addLayout(row)
        lay.addWidget(c)
        lay.addStretch(1)
        return w

    def _about(self) -> QWidget:
        w, lay = page("About TABRIX")
        top = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(logo_pixmap(72))
        top.addWidget(logo)
        txt = QVBoxLayout()
        name = QLabel(APP_NAME)
        name.setStyleSheet("font-size: 22pt; font-weight: 700;")
        tag = QLabel(APP_TAGLINE)
        tag.setObjectName("Muted")
        ver = QLabel(f"Version {__version__}")
        txt.addWidget(name)
        txt.addWidget(tag)
        txt.addWidget(ver)
        top.addLayout(txt)
        top.addStretch(1)
        lay.addLayout(top)
        c, cl = card()
        cl.addWidget(heading("Privacy"))
        p = QLabel("TABRIX works offline. TABRIX AI runs only on this computer using models you install "
                   "yourself; your spreadsheets are never sent to an online service, and TABRIX never "
                   "downloads models on its own.")
        p.setWordWrap(True)
        cl.addWidget(p)
        lay.addWidget(c)
        c, cl = card()
        cl.addWidget(heading("System"))
        from PySide6 import __version__ as pyside_version
        try:
            import openpyxl
            ox = openpyxl.__version__
        except Exception:
            ox = "unavailable"
        for line in (f"Python {platform.python_version()} · Qt for Python {pyside_version} · openpyxl {ox}",
                     f"{platform.system()} {platform.release()} ({platform.machine()})"):
            lab = QLabel(line)
            lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
            cl.addWidget(lab)
        lay.addWidget(c)
        c, cl = card()
        cl.addWidget(heading("Open-source components"))
        lic = QLabel("Qt for Python (LGPLv3) · openpyxl (MIT) · Lucide icons (ISC)")
        lic.setWordWrap(True)
        cl.addWidget(lic)
        lay.addWidget(c)
        lay.addStretch(1)
        return w
