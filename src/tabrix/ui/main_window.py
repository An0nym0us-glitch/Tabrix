"""The TABRIX main window.

Owns one Document at a time and wires the grid, formula bar, sheet tabs and
status bar together. File operations go through tabrix.fileio; spreadsheet
changes go through the Document API (undoable).
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QByteArray, Qt, QTimer
from PySide6.QtGui import QAction, QCloseEvent, QGuiApplication, QIcon, QKeySequence
from PySide6.QtWidgets import (QColorDialog, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QMainWindow,
                               QMenu, QMessageBox, QSplitter, QToolButton, QVBoxLayout, QWidget)

from tabrix import APP_NAME
from tabrix.engine.address import CellRange, cell_name, parse_range
from tabrix.engine.clipboard import ClipData
from tabrix.engine.document import Document, FormulaSyntaxError
from tabrix.engine.workbook import Workbook, WorkbookError
from tabrix.fileio.registry import FileFormatError, open_document, open_filter, save_document, save_filter

from tabrix.ai.assistant import AssistantService
from tabrix.engine.formula.functions import function_names

from .ai_panel import AIPanel
from .charts import ChartLayer
from .commands import SheetCommands
from .features import Features
from .formula_bar import FormulaBar
from .grid.grid_widget import GridWidget
from .grid.selection import Selection
from .icons import icon, logo_pixmap, retint, set_icon_colors
from .ribbon.home_tab import HomeTab
from .ribbon.ribbon import RibbonBar
from .ribbon.tabs import build_tabs
from .sheet_tabs import SheetTabs
from .status_bar import StatusBar
from .theme import apply_theme, resolve_theme

log = logging.getLogger(__name__)


class TitleBar(QFrame):
    """Branded strip with the quick access toolbar (the OS title bar stays native)."""

    def __init__(self, window: "MainWindow"):
        super().__init__(window)
        self.setObjectName("TitleBar")
        self.setFixedHeight(34)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 0, 8, 0)
        lay.setSpacing(4)
        logo = QLabel()
        logo.setPixmap(logo_pixmap(20))
        lay.addWidget(logo)
        name = QLabel("TABRIX")
        name.setObjectName("AppTitle")
        lay.addWidget(name)
        lay.addSpacing(12)
        self.quick: list[QToolButton] = []
        for act in (window.act_save, window.act_undo, window.act_redo):
            b = QToolButton()
            b.setDefaultAction(act)
            b.setToolButtonStyle(Qt.ToolButtonIconOnly)
            lay.addWidget(b)
            self.quick.append(b)
        lay.addStretch(1)
        self.doc_title = QLabel("")
        lay.addWidget(self.doc_title)
        lay.addStretch(1)
        self.right_box = QHBoxLayout()
        lay.addLayout(self.right_box)


class MainWindow(QMainWindow):
    def __init__(self, ctx, path: Optional[Path] = None):
        super().__init__()
        self.ctx = ctx
        self.config = ctx.config
        self.doc = Document(Workbook([f"Sheet{i + 1}" for i in range(int(self.config.get("spreadsheet.default_sheet_count", 1)))]))
        self._apply_default_font()
        self.sheet_index = 0
        self._sheet_state: dict[int, tuple[Selection, tuple[int, int]]] = {}
        self.clip: Optional[ClipData] = None
        self._clip_text: Optional[str] = None
        self.setWindowTitle(APP_NAME)
        self.resize(1360, 860)
        self._build_actions()
        self._build_ui()
        self._build_ribbon()
        self.apply_theme(self.config.get("appearance.theme", "light"))
        self._restore_geometry()
        self.doc.undo.listeners.append(self._on_undo_changed)
        if path is not None:
            QTimer.singleShot(0, lambda: self.open_path(path))
        self._refresh_all()

    # ------------------------------------------------------------------ construction
    def _action(self, text: str, icon_name: Optional[str], slot, shortcut=None, tip: str = "") -> QAction:
        act = QAction(icon(icon_name) if icon_name else QIcon(), text, self)
        if shortcut is not None:
            seqs: list[QKeySequence] = []
            for sc in (shortcut if isinstance(shortcut, list) else [shortcut]):
                # expand platform standard keys; de-duplicate so no shortcut becomes ambiguous
                for seq in (QKeySequence.keyBindings(sc) if isinstance(sc, QKeySequence.StandardKey) else [QKeySequence(sc)]):
                    if not seq.isEmpty() and seq not in seqs:
                        seqs.append(seq)
            act.setShortcuts(seqs)
            act.setShortcutContext(Qt.WindowShortcut)
        first = act.shortcut().toString(QKeySequence.NativeText)
        act.setToolTip(tip or (f"{text} ({first})" if first else text))
        act.triggered.connect(slot)
        act._icon_name = icon_name  # re-tinted on theme change
        self.addAction(act)
        return act

    def _build_actions(self) -> None:
        A = self._action
        self.act_new = A("New", "file-plus", self.new_document, QKeySequence.New)
        self.act_open = A("Open…", "folder-open", self.open_dialog, QKeySequence.Open)
        self.act_save = A("Save", "save", self.save, QKeySequence.Save)
        self.act_save_as = A("Save As…", "save", self.save_as, QKeySequence("F12"))
        self.act_undo = A("Undo", "undo-2", self.undo, QKeySequence.Undo)
        self.act_redo = A("Redo", "redo-2", self.redo, [QKeySequence("Ctrl+Y"), QKeySequence.StandardKey.Redo])
        self.act_cut = A("Cut", "scissors", lambda: self.copy(cut=True), QKeySequence.Cut)
        self.act_copy = A("Copy", "copy", self.copy, QKeySequence.Copy)
        self.act_paste = A("Paste", "clipboard-paste", self.paste, QKeySequence.Paste)
        self.act_select_all = A("Select All", None, self.select_all, QKeySequence.SelectAll)
        self.act_new_sheet = A("New Sheet", "square-plus", self.add_sheet, QKeySequence("Shift+F11"))
        self.act_next_sheet = A("Next Sheet", None, lambda: self.switch_sheet(self.sheet_index + 1),
                                QKeySequence("Ctrl+PgDown"))
        self.act_prev_sheet = A("Previous Sheet", None, lambda: self.switch_sheet(self.sheet_index - 1),
                                QKeySequence("Ctrl+PgUp"))

    def _build_ui(self) -> None:
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.title_bar = TitleBar(self)
        root.addWidget(self.title_bar)
        self.ribbon_slot = QVBoxLayout()   # the ribbon is inserted here
        self.ribbon_slot.setContentsMargins(0, 0, 0, 0)
        root.addLayout(self.ribbon_slot)
        self.formula_bar = FormulaBar()
        root.addWidget(self.formula_bar)
        self.work_area = QHBoxLayout()     # grid + side panels (AI assistant)
        self.work_area.setContentsMargins(0, 0, 0, 0)
        self.work_area.setSpacing(0)
        self.grid = GridWidget(self.doc, self.current_sheet)
        self.grid.enter_moves = self.config.get("spreadsheet.enter_moves", "down")
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self.grid)
        self.work_area.addWidget(self.splitter, 1)
        root.addLayout(self.work_area, 1)
        self.sheet_tabs = SheetTabs()
        root.addWidget(self.sheet_tabs)
        self.setCentralWidget(central)
        self.status = StatusBar()
        self.setStatusBar(self.status)

        g = self.grid
        g.selectionChanged.connect(self._on_selection)
        g.editTextChanged.connect(self.formula_bar.mirror)
        g.editingStateChanged.connect(self._on_editing)
        g.editError.connect(lambda msg: QMessageBox.warning(self, APP_NAME, msg))
        g.zoomChanged.connect(self._on_zoom)
        fb = self.formula_bar
        fb.textEdited.connect(self.grid.set_editor_text)
        fb.commitRequested.connect(self._formula_commit)
        fb.cancelRequested.connect(self.grid.cancel_edit)
        fb.nameBoxEntered.connect(self.goto)
        st = self.sheet_tabs
        st.currentChanged.connect(self.switch_sheet)
        st.addRequested.connect(self.add_sheet)
        st.renameRequested.connect(self.rename_sheet)
        st.deleteRequested.connect(self.delete_sheet)
        st.duplicateRequested.connect(self.duplicate_sheet)
        st.moved.connect(self._sheet_moved)
        st.tabColorRequested.connect(self.tab_color)
        self.status.zoomRequested.connect(self.grid.set_zoom)
        self.grid.set_zoom(int(self.config.get("spreadsheet.default_zoom", 100)))

    def _build_ribbon(self) -> None:
        self.cmds = SheetCommands(self)
        self.feat = Features(self)
        self.ribbon = RibbonBar()
        self.ribbon.fileRequested.connect(self._file_menu)
        self.home_tab = HomeTab(self.ribbon, self, self.cmds)
        build_tabs(self.ribbon, self, self.cmds, self.feat)
        for act in (self.feat.ai_panel, self.feat.settings):
            b = QToolButton()
            b.setDefaultAction(act)
            b.setAutoRaise(True)
            b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon if act is self.feat.ai_panel else Qt.ToolButtonIconOnly)
            self.ribbon.right_area.addWidget(b)
        self.ribbon.set_collapsed(bool(self.config.get("appearance.ribbon_collapsed", False)))
        self.ribbon_slot.addWidget(self.ribbon)
        self.act_toggle_ribbon = self._action("Collapse Ribbon", None, self._toggle_ribbon, QKeySequence("Ctrl+F1"))
        self.grid.contextMenuRequested.connect(self.cmds.show_context_menu)
        self.grid.selectionFinished.connect(self.cmds.finish_format_painter)
        self.grid.escapePressed.connect(self.cmds.cancel_format_painter)
        self.grid.filterButtonClicked.connect(self.feat.show_filter_popup)
        # floating charts
        self.chart_layer = ChartLayer(self.grid, lambda: self.doc, self._on_undo_changed)
        self.grid.viewChanged.connect(self.chart_layer.sync)
        # AI assistant
        cfg = self.config
        self.assistant = AssistantService(self.ctx.models, lambda: cfg.get("ai.active_edition", "lite"),
                                          lambda ed: cfg.get(f"ai.selected.{ed}"), function_names)
        self.ai_panel = AIPanel(self, self.assistant)
        self.ai_panel.closeRequested.connect(lambda: self.show_ai_panel(False))
        self.ai_panel.settingsRequested.connect(lambda: self.open_settings("AI Models"))
        self.ai_panel.statusChanged.connect(self.status.set_ai_status)
        self.status.aiClicked.connect(self.toggle_ai_panel)
        self.splitter.addWidget(self.ai_panel)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.ai_panel.refresh_status()
        self.show_ai_panel(bool(cfg.get("ai.panel_visible", False)))
        self.formula_bar.setVisible(bool(cfg.get("appearance.show_formula_bar", True)))
        self.status.setVisible(bool(cfg.get("appearance.show_status_bar", True)))

    # ------------------------------------------------------------------ AI panel / settings
    def show_ai_panel(self, visible: bool) -> None:
        self.ai_panel.setVisible(visible)
        if visible:
            total = max(800, self.splitter.width())
            self.splitter.setSizes([total - 380, 380])
            self.ai_panel.refresh_status()
            self.ai_panel.input.setFocus()
        else:
            self.grid.setFocus()
        self.feat.ai_panel.setChecked(visible)
        self.config.set("ai.panel_visible", visible)

    def toggle_ai_panel(self) -> None:
        self.show_ai_panel(not self.ai_panel.isVisible())

    def open_settings(self, page: str = "General") -> None:
        from .settings import SettingsDialog
        dlg = SettingsDialog(self.ctx, self, page)
        dlg.ai_page.unload_hook = self.assistant.unload
        dlg.settingChanged.connect(self._on_setting_changed)
        dlg.modelsChanged.connect(self.ai_panel.refresh_status)
        dlg.exec()
        dlg.deleteLater()
        self.ai_panel.refresh_status()

    def _on_setting_changed(self, key: str) -> None:
        cfg = self.config
        if key == "appearance.theme":
            self.apply_theme(cfg.get("appearance.theme", "light"))
        elif key == "spreadsheet.enter_moves":
            self.grid.enter_moves = cfg.get("spreadsheet.enter_moves", "down")
        elif key == "appearance.show_formula_bar":
            self.formula_bar.setVisible(bool(cfg.get(key, True)))
        elif key == "appearance.show_status_bar":
            self.status.setVisible(bool(cfg.get(key, True)))
        elif key in ("ai.active_edition", "ai.models_dir"):
            self.assistant.unload()
            self.ai_panel.refresh_status()
        self.feat.sync()

    def set_theme_setting(self, name: str) -> None:
        self.config.set("appearance.theme", name)
        self.config.save()
        self.apply_theme(name)
        self.feat.sync()

    def _toggle_ribbon(self) -> None:
        self.ribbon.set_collapsed(not self.ribbon.collapsed)
        self.config.set("appearance.ribbon_collapsed", self.ribbon.collapsed)

    def _file_menu(self) -> None:
        m = QMenu(self)
        for a in (self.act_new, self.act_open):
            m.addAction(a)
        limit = int(self.config.get("general.max_recent_files", 10))
        recent = [p for p in self.config.get("general.recent_files", []) if p][:limit]
        rm = m.addMenu("Open Recent")
        rm.setEnabled(bool(recent))
        for p in recent:
            rm.addAction(Path(p).name, lambda path=p: self.open_path(Path(path))).setToolTip(p)
        rm.setToolTipsVisible(True)
        m.addSeparator()
        for a in (self.act_save, self.act_save_as):
            m.addAction(a)
        m.addAction(self.feat.import_csv)
        m.addSeparator()
        m.addAction(self.feat.settings)
        m.addAction(self.feat.ai_models)
        m.addSeparator()
        m.addAction("About TABRIX", lambda: self.open_settings("About TABRIX"))
        m.addAction("Exit", self.close)
        m.exec(self.ribbon.file_btn.mapToGlobal(self.ribbon.file_btn.rect().bottomLeft()))

    def _apply_default_font(self) -> None:
        self.doc.wb.default_font_family = self.config.get("spreadsheet.default_font_family", "Calibri")
        self.doc.wb.default_font_size = float(self.config.get("spreadsheet.default_font_size", 11))
        for s in self.doc.wb.sheets:
            s.show_gridlines = bool(self.config.get("spreadsheet.show_gridlines", True))

    # ------------------------------------------------------------------ theme
    def apply_theme(self, name: str) -> None:
        from PySide6.QtWidgets import QApplication
        theme = resolve_theme(name)
        self.theme = theme
        set_icon_colors(theme.icon, theme.border_strong)
        apply_theme(QApplication.instance(), theme)
        for act in self.actions():
            name_ = getattr(act, "_icon_name", None)
            if name_:
                act.setIcon(icon(name_))
        for b in self.title_bar.quick:
            b.defaultAction().setIcon(icon(getattr(b.defaultAction(), "_icon_name", "save"), theme.titlebar_text))
        retint(self)
        if hasattr(self, "home_tab"):
            self.home_tab.retint()
        self.grid.set_theme(theme)
        if hasattr(self, "chart_layer"):
            self.chart_layer.sync()

    # ------------------------------------------------------------------ helpers
    @property
    def current_sheet(self):
        sheets = self.doc.wb.sheets
        return sheets[min(self.sheet_index, len(sheets) - 1)]

    def _refresh_all(self) -> None:
        sheets = self.doc.wb.sheets
        self.sheet_index = max(0, min(self.sheet_index, len(sheets) - 1))
        self.sheet_tabs.set_sheets([s.name for s in sheets], self.sheet_index, [s.tab_color for s in sheets])
        if self.grid.sheet is not self.current_sheet:
            sel, scroll = self._sheet_state.get(self.current_sheet.id, (None, (0, 0)))
            self.grid.set_sheet(self.current_sheet, sel, scroll)
        self.grid.refresh()
        self._update_title()
        self._on_selection()
        self._on_undo_changed()

    def _update_title(self) -> None:
        mark = " •" if self.doc.modified else ""
        self.setWindowTitle(f"{self.doc.title}{mark} — {APP_NAME}")
        self.title_bar.doc_title.setText(f"{self.doc.title}{mark}")

    def _on_undo_changed(self) -> None:
        u = self.doc.undo
        self.act_undo.setEnabled(u.can_undo)
        self.act_redo.setEnabled(u.can_redo)
        self.act_undo.setToolTip(f"Undo {u.undo_label} (Ctrl+Z)" if u.can_undo else "Undo (Ctrl+Z)")
        self.act_redo.setToolTip(f"Redo {u.redo_label} (Ctrl+Y)" if u.can_redo else "Redo (Ctrl+Y)")
        self._update_title()
        self.grid.viewport().update()
        if hasattr(self, "chart_layer"):
            self.chart_layer.sync()
            self.feat.sync()

    def _on_selection(self) -> None:
        r, c = self.grid.sel.active
        cell = self.current_sheet.get(r, c)
        rng = self.grid.sel.current
        address = cell_name(r, c) if self.grid.sel.is_single_cell() else (
            f"{rng.rows}R x {rng.cols}C" if self.grid._drag else cell_name(r, c))
        if not self.grid.editing:
            self.formula_bar.show_cell(address, cell.input_text if cell else "")
        self.status.update_stats(self.current_sheet, self.grid.sel.ranges)
        if hasattr(self, "cmds"):
            self.cmds.sync()
            self.home_tab.sync()
            self.feat.sync()
        circ = [self.doc.wb.describe_key(k) for k in sorted(self.doc.wb.circular_cells)]
        self.status.message.setText(f"Circular References: {circ[0]}" if circ else "")

    def _on_editing(self, editing: bool) -> None:
        self.formula_bar.set_editing(editing)
        self.status.set_mode("Enter" if editing else "Ready")
        if not editing:
            self._on_selection()

    def _on_zoom(self, percent: int) -> None:
        self.status.set_zoom(percent)

    def _formula_commit(self, direction: int) -> None:
        if not self.grid.editing:
            self.grid.set_editor_text(self.formula_bar.edit.text())
        if direction == 0:
            self.grid.commit_edit(move=(0, 0))
        else:
            self.grid.commit_edit(move=(direction, 0))
        self.grid.setFocus()

    def goto(self, text: str) -> None:
        sheet_name, _, ref = text.rpartition("!")
        try:
            if sheet_name:
                target = self.doc.wb.sheet_by_name(sheet_name.strip("'"))
                if target is None:
                    raise ValueError
                self.switch_sheet(self.doc.wb.sheets.index(target))
            rng = parse_range(ref)
        except ValueError:
            QMessageBox.warning(self, APP_NAME, f"'{text}' is not a valid cell reference or range.")
            return
        self.grid.select_range(rng)
        self.grid.setFocus()

    # ------------------------------------------------------------------ files
    def _confirm_discard(self) -> bool:
        if not self.doc.modified:
            return True
        btn = QMessageBox.question(self, APP_NAME, f"Do you want to save the changes you made to '{self.doc.title}'?",
                                   QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        if btn == QMessageBox.Save:
            return self.save()
        return btn == QMessageBox.Discard

    def _set_document(self, doc: Document) -> None:
        self.doc.undo.listeners.clear()
        self.doc = doc
        self.doc.undo.listeners.append(self._on_undo_changed)
        self.grid.doc = doc
        self.sheet_index = 0
        self._sheet_state.clear()
        self.clip = None
        self.grid.set_copy_marquee(None)
        self.grid.set_sheet(doc.wb.sheets[0])
        self._refresh_all()

    def new_document(self) -> None:
        if not self._confirm_discard():
            return
        self._set_document(Document(Workbook([f"Sheet{i + 1}" for i in range(
            int(self.config.get("spreadsheet.default_sheet_count", 1)))])))
        self._apply_default_font()
        self.grid.refresh()

    def open_dialog(self) -> None:
        if not self._confirm_discard():
            return
        start = str(self.doc.path.parent) if self.doc.path else str(Path.home())
        path, _ = QFileDialog.getOpenFileName(self, "Open", start, open_filter())
        if path:
            self.open_path(Path(path), confirm=False)

    def open_path(self, path: Path, confirm: bool = True) -> None:
        if confirm and not self._confirm_discard():
            return
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            doc = open_document(path)
        except FileFormatError as exc:
            QGuiApplication.restoreOverrideCursor()
            QMessageBox.critical(self, APP_NAME, str(exc))
            return
        QGuiApplication.restoreOverrideCursor()
        self._set_document(doc)
        self.config.add_recent_file(str(path))
        self.config.save()
        if doc.load_warnings:
            QMessageBox.information(self, APP_NAME, "\n\n".join(doc.load_warnings))

    def save(self) -> bool:
        if self.grid.editing and not self.grid.commit_edit(move=(0, 0)):
            return False
        if self.doc.path is None:
            return self.save_as()
        return self._save_to(self.doc.path)

    def save_as(self) -> bool:
        if self.grid.editing and not self.grid.commit_edit(move=(0, 0)):
            return False
        start = str(self.doc.path if self.doc.path else Path.home() / "Book1.xlsx")
        path, _ = QFileDialog.getSaveFileName(self, "Save As", start, save_filter())
        if not path:
            return False
        p = Path(path)
        if not p.suffix:
            p = p.with_suffix(".xlsx")
        return self._save_to(p)

    def _save_to(self, path: Path) -> bool:
        try:
            warnings = save_document(self.doc, path, self.sheet_index)
        except FileFormatError as exc:
            QMessageBox.critical(self, APP_NAME, str(exc))
            return False
        self.config.add_recent_file(str(path))
        self.config.save()
        self._update_title()
        self.status.message.setText(f"Saved {path.name}")
        for w in warnings:
            QMessageBox.information(self, APP_NAME, w)
        return True

    # ------------------------------------------------------------------ edit
    def undo(self) -> None:
        if self.grid.editing:
            self.grid.editor.undo()
            return
        if self.doc.undo.undo() is not None:
            self._after_structural_change()

    def redo(self) -> None:
        if self.grid.editing:
            self.grid.editor.redo()
            return
        if self.doc.undo.redo() is not None:
            self._after_structural_change()

    def _after_structural_change(self) -> None:
        if self.current_sheet not in self.doc.wb.sheets or self.grid.sheet not in self.doc.wb.sheets:
            self.sheet_index = min(self.sheet_index, len(self.doc.wb.sheets) - 1)
        self._refresh_all()

    def copy(self, cut: bool = False) -> None:
        if self.grid.editing:
            (self.grid.editor.cut if cut else self.grid.editor.copy)()
            return
        if len(self.grid.sel.ranges) > 1:
            QMessageBox.information(self, APP_NAME, "This action won't work on multiple selections.")
            return
        rng = self.grid.sel.current
        self.clip = self.doc.copy(self.current_sheet, rng, cut=cut)
        self._clip_text = self.clip.text
        QGuiApplication.clipboard().setText(self.clip.text)
        self.grid.set_copy_marquee(self.doc._clip_to_data(self.current_sheet, rng))

    def paste(self) -> None:
        if self.grid.editing:
            self.grid.editor.paste()
            return
        sheet = self.current_sheet
        r, c = self.grid.sel.current.r1, self.grid.sel.current.c1
        sys_text = QGuiApplication.clipboard().text()
        if self.clip is not None and sys_text == self._clip_text:
            target = self.grid.sel.current if len(self.grid.sel.ranges) == 1 else None
            dest = self.doc.paste(sheet, self.clip, r, c, target)
            if self.clip.cut:
                self.clip = None
                self.grid.set_copy_marquee(None)
        elif sys_text:
            dest = self.doc.paste_text(sheet, sys_text, r, c)
        else:
            return
        self.grid.select_range(dest, (r, c))
        self.grid.refresh()

    def select_all(self) -> None:
        if self.grid.editing:
            self.grid.editor.selectAll()
            return
        self.grid.sel.select_all()
        self.grid._after_selection(scroll=False)

    # ------------------------------------------------------------------ sheets
    def _remember_sheet_state(self) -> None:
        self._sheet_state[self.grid.sheet.id] = (self.grid.sel, (self.grid.top_row, self.grid.left_col))

    def switch_sheet(self, index: int) -> None:
        if not 0 <= index < len(self.doc.wb.sheets) or index == self.sheet_index and \
                self.grid.sheet is self.current_sheet:
            return
        if self.grid.editing and not self.grid.commit_edit(move=(0, 0)):
            self.sheet_tabs.set_sheets([s.name for s in self.doc.wb.sheets], self.sheet_index)
            return
        self._remember_sheet_state()
        self.sheet_index = index
        self._refresh_all()

    def add_sheet(self) -> None:
        self._remember_sheet_state()
        sheet = self.doc.add_sheet(index=self.sheet_index + 1)
        sheet.show_gridlines = bool(self.config.get("spreadsheet.show_gridlines", True))
        self.sheet_index = self.doc.wb.sheets.index(sheet)
        self._refresh_all()

    def rename_sheet(self, index: int) -> None:
        sheet = self.doc.wb.sheets[index]
        name, ok = QInputDialog.getText(self, "Rename Sheet", "Sheet name:", text=sheet.name)
        if not ok or name == sheet.name:
            return
        try:
            self.doc.rename_sheet(sheet, name)
        except WorkbookError as exc:
            QMessageBox.warning(self, APP_NAME, str(exc))
        self._refresh_all()

    def delete_sheet(self, index: int) -> None:
        sheet = self.doc.wb.sheets[index]
        if sheet.cells and QMessageBox.question(
                self, APP_NAME, f"Sheet '{sheet.name}' may contain data. Delete it?\n\nYou can undo this with Ctrl+Z.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            self.doc.remove_sheet(sheet)
        except WorkbookError as exc:
            QMessageBox.warning(self, APP_NAME, str(exc))
            return
        self.sheet_index = min(index, len(self.doc.wb.sheets) - 1)
        self.grid.set_sheet(self.current_sheet)
        self._refresh_all()

    def duplicate_sheet(self, index: int) -> None:
        new = self.doc.duplicate_sheet(self.doc.wb.sheets[index])
        self.sheet_index = self.doc.wb.sheets.index(new)
        self._refresh_all()

    def _sheet_moved(self, frm: int, to: int) -> None:
        sheet = self.doc.wb.sheets[frm]
        self.doc.move_sheet(sheet, to)
        self.sheet_index = self.doc.wb.sheets.index(self.grid.sheet)
        self._refresh_all()

    def tab_color(self, index: int) -> None:
        from PySide6.QtGui import QColor
        sheet = self.doc.wb.sheets[index]
        col = QColorDialog.getColor(QColor(sheet.tab_color or "#0E8A6E"), self, "Tab Color")
        if col.isValid():
            self.doc.set_sheet_option(sheet, "Tab Color", tab_color=col.name().upper())
            self._refresh_all()

    # ------------------------------------------------------------------ window state
    def _restore_geometry(self) -> None:
        geo = self.config.get("general.window_geometry")
        if geo and self.config.get("general.restore_window_geometry", True):
            try:
                self.restoreGeometry(QByteArray.fromBase64(geo.encode()))
            except Exception:
                log.debug("Could not restore window geometry", exc_info=True)

    def closeEvent(self, e: QCloseEvent) -> None:
        if self.grid.editing:
            self.grid.commit_edit(move=(0, 0))
        if self.config.get("general.confirm_on_close", True) and not self._confirm_discard():
            e.ignore()
            return
        self.config.set("general.window_geometry", bytes(self.saveGeometry().toBase64()).decode())
        self.config.save()
        if self.ai_panel._cancel is not None:
            self.ai_panel._cancel.cancel()
        self.assistant.unload()
        e.accept()

    def show_formula_error(self, exc: FormulaSyntaxError) -> None:
        QMessageBox.warning(self, APP_NAME, f"There's a problem with this formula.\n\n{exc}")

    def selection_ranges(self) -> list[CellRange]:
        return list(self.grid.sel.ranges)
