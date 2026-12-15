"""Settings → AI Models: model directory, Standard/Lite editions, import, validation, removal.

Nothing here downloads anything. Models are installed only when the user
imports a package they downloaded themselves from the official website.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QMenu, QMessageBox, QPushButton, QRadioButton, QToolButton, QVBoxLayout, QWidget)

from tabrix import APP_NAME
from tabrix.ai.manifest import MANIFEST_NAME, ManifestError
from tabrix.ai.model_manager import (NO_MODEL_MESSAGE, ImportCancelled, InstalledModel, ModelImportError,
                                     ModelStatus, check_compatibility, format_bytes, system_ram_mb, validate_package)
from tabrix.ai.runtime.registry import available_backends, discovery_errors, get_backend
from tabrix.core.paths import resolve_models_dir

from ..workers import run_with_progress
from .common import card, heading, open_folder

if TYPE_CHECKING:
    from tabrix.app import AppContext

log = logging.getLogger(__name__)

EDITION_INFO = {
    "standard": ("TABRIX Standard", "For typical desktop and laptop PCs. Higher quality answers; needs more "
                                    "memory."),
    "lite": ("TABRIX Lite", "For low-end computers with about 4 GB of RAM. Runs on the CPU."),
}


def status_pill(status: ModelStatus) -> QLabel:
    lab = QLabel(status.value)
    lab.setObjectName("StatusPill")
    lab.setProperty("status", {"Installed": "installed", "Not Installed": "missing", "Invalid": "invalid"}[status.value])
    return lab


class EditionCard(QWidget):
    """One edition (Standard or Lite): status, installed models, details and actions."""

    def __init__(self, page_: "AIModelsPage", edition: str):
        super().__init__()
        self.page, self.edition = page_, edition
        frame, lay = card()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        title, desc = EDITION_INFO[edition]
        top = QHBoxLayout()
        top.addWidget(heading(title))
        self.pill_holder = QHBoxLayout()
        top.addLayout(self.pill_holder)
        top.addStretch(1)
        self.import_btn = QToolButton()
        self.import_btn.setText("Import Model")
        self.import_btn.setPopupMode(QToolButton.MenuButtonPopup)
        self.import_btn.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.import_btn.clicked.connect(lambda: page_.import_from_file())
        m = QMenu(self.import_btn)
        m.addAction("From Package File (.tabrixmodel, .zip)…", page_.import_from_file)
        m.addAction("From Extracted Folder…", page_.import_from_folder)
        self.import_btn.setMenu(m)
        top.addWidget(self.import_btn)
        open_btn = QPushButton("Open Folder")
        open_btn.clicked.connect(lambda: open_folder(self, page_.manager.edition_dir(edition)))
        top.addWidget(open_btn)
        lay.addLayout(top)
        d = QLabel(desc)
        d.setObjectName("Muted")
        d.setWordWrap(True)
        lay.addWidget(d)
        self.path_label = QLabel()
        self.path_label.setObjectName("Muted")
        self.path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.path_label)

        row = QHBoxLayout()
        row.addWidget(QLabel("Model:"))
        self.combo = QComboBox()
        self.combo.setMinimumWidth(320)
        self.combo.currentIndexChanged.connect(self._combo_changed)
        row.addWidget(self.combo, 1)
        self.verify_btn = QPushButton("Verify")
        self.verify_btn.setToolTip("Re-check every file of the selected model, including checksums")
        self.verify_btn.clicked.connect(self.verify)
        self.remove_btn = QPushButton("Remove")
        self.remove_btn.setProperty("danger", True)
        self.remove_btn.clicked.connect(self.remove)
        row.addWidget(self.verify_btn)
        row.addWidget(self.remove_btn)
        lay.addLayout(row)
        self.details = QLabel()
        self.details.setWordWrap(True)
        self.details.setTextFormat(Qt.RichText)
        self.details.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.details)
        self.models: list[InstalledModel] = []

    def refresh(self) -> None:
        mgr = self.page.manager
        while self.pill_holder.count():
            self.pill_holder.takeAt(0).widget().deleteLater()
        self.pill_holder.addWidget(status_pill(mgr.edition_status(self.edition)))
        self.path_label.setText(f"Folder: {mgr.edition_dir(self.edition)}")
        self.models = mgr.models(self.edition)
        selected = self.page.config.get(f"ai.selected.{self.edition}")
        resolved = mgr.resolve_selected(self.edition, selected)
        self.combo.blockSignals(True)
        self.combo.clear()
        for m in self.models:
            label = m.display_name + ("" if m.status is ModelStatus.INSTALLED else "  (invalid)")
            self.combo.addItem(label, m.key)
        if resolved is not None:
            self.combo.setCurrentIndex([m.key for m in self.models].index(resolved.key))
        elif self.models:
            self.combo.setCurrentIndex(0)
        self.combo.setEnabled(bool(self.models))
        if not self.models:
            self.combo.addItem("No model installed")
            self.combo.setEnabled(False)
        self.combo.blockSignals(False)
        self._show_details()

    def current(self) -> Optional[InstalledModel]:
        i = self.combo.currentIndex()
        return self.models[i] if 0 <= i < len(self.models) else None

    def _combo_changed(self, _i: int) -> None:
        m = self.current()
        if m is not None and m.status is ModelStatus.INSTALLED:
            self.page.config.set(f"ai.selected.{self.edition}", m.key)
            self.page.config.save()
            self.page.modelsChanged.emit()
        self._show_details()

    def _show_details(self) -> None:
        m = self.current()
        self.verify_btn.setEnabled(m is not None and m.manifest is not None)
        self.remove_btn.setEnabled(m is not None)
        if m is None:
            self.details.setText(f"<i>{NO_MODEL_MESSAGE}</i>")
            return
        rows = []
        if m.manifest is not None:
            mf = m.manifest
            backend = get_backend(mf.runtime_id)
            rows += [("Name", mf.name), ("Version", mf.version), ("Publisher", mf.publisher or "—"),
                     ("Size on disk", format_bytes(mf.total_size)), ("Parameters", mf.parameters or "—"),
                     ("Quantization", mf.quantization or "—"),
                     ("Context length", f"{mf.context_length:,} tokens" if mf.context_length else "—"),
                     ("Runtime", f"{mf.runtime_id}" + (f" (installed: {backend.version})" if backend else
                                                       " (not included in this build)")),
                     ("Minimum memory", f"{mf.min_ram_mb:,} MB" if mf.min_ram_mb else "—"),
                     ("Capabilities", ", ".join(c.replace("_", " ") for c in mf.capabilities) or "—"),
                     ("License", mf.license or "—")]
        rows.append(("Location", str(m.folder)))
        html = "<table cellspacing='2'>" + "".join(
            f"<tr><td style='padding-right:12px; color: gray'>{k}</td><td>{_esc(v)}</td></tr>" for k, v in rows) \
            + "</table>"
        if m.status is ModelStatus.INVALID:
            html += "<p><b>This model is invalid:</b></p><ul>" + "".join(f"<li>{_esc(p)}</li>" for p in m.problems) \
                + "</ul>"
        elif m.compatibility is not None:
            comp = m.compatibility
            ok = "✔" if comp.can_run else "✖"
            html += f"<p><b>Compatibility:</b> {ok} {_esc(comp.runtime_message)}</p>"
            if comp.notes:
                html += "<ul>" + "".join(f"<li>{_esc(n)}</li>" for n in comp.notes) + "</ul>"
        self.details.setText(html)

    def verify(self) -> None:
        m = self.current()
        if m is None:
            return
        ok, result = run_with_progress(self, "Verifying model",
                                       lambda progress: validate_package(m.folder, self.edition, True, progress))
        if not ok:
            if not isinstance(result, ImportCancelled):
                QMessageBox.warning(self, APP_NAME, f"Verification failed: {result}")
            return
        manifest, problems = result
        if problems or manifest is None:
            QMessageBox.warning(self, APP_NAME, "The model has problems:\n\n• " + "\n• ".join(problems))
        else:
            comp = check_compatibility(manifest)
            extra = "" if comp.can_run else f"\n\nIt cannot run yet: {comp.runtime_message}"
            QMessageBox.information(self, APP_NAME, f"{manifest.name} {manifest.version} passed verification. "
                                                    f"All files are present and intact.{extra}")
        self.page.rescan()

    def remove(self) -> None:
        m = self.current()
        if m is None:
            return
        if QMessageBox.question(self, APP_NAME, f"Remove {m.display_name}?\n\nThis deletes:\n{m.folder}",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.page.assistant_unload()
        try:
            self.page.manager.remove_model(m)
        except (ModelImportError, OSError) as exc:
            QMessageBox.warning(self, APP_NAME, f"The model could not be removed: {exc}")
        if self.page.config.get(f"ai.selected.{self.edition}") == m.key:
            self.page.config.set(f"ai.selected.{self.edition}", None)
            self.page.config.save()
        self.page.rescan()


def _esc(s: str) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


class AIModelsPage(QWidget):
    modelsChanged = Signal()
    settingChanged = Signal(str)

    def __init__(self, ctx: "AppContext", parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.config = ctx.config
        self.manager = ctx.models
        self.unload_hook = None   # set by the main window so a removed model is unloaded first
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(12)
        t = QLabel("AI Models")
        t.setObjectName("PageTitle")
        lay.addWidget(t)
        sub = QLabel("TABRIX AI runs entirely on this computer. Models are not included with TABRIX and are never "
                     "downloaded automatically: download a model from the official TABRIX website, then import "
                     "it here.")
        sub.setObjectName("Muted")
        sub.setWordWrap(True)
        lay.addWidget(sub)
        self.banner = QLabel(NO_MODEL_MESSAGE)
        self.banner.setObjectName("WarningBanner")
        self.banner.setWordWrap(True)
        lay.addWidget(self.banner)

        # model directory
        c, cl = card()
        cl.addWidget(heading("Model directory"))
        row = QHBoxLayout()
        self.dir_edit = QLineEdit()
        self.dir_edit.setReadOnly(True)
        row.addWidget(self.dir_edit, 1)
        browse = QPushButton("Browse Folder…")
        browse.clicked.connect(self.browse_folder)
        row.addWidget(browse)
        open_btn = QPushButton("Open Model Folder")
        open_btn.clicked.connect(lambda: open_folder(self, self.manager.models_dir))
        row.addWidget(open_btn)
        reset = QPushButton("Use Default")
        reset.clicked.connect(self.reset_folder)
        row.addWidget(reset)
        cl.addLayout(row)
        hint = QLabel("TABRIX looks for Standard models in the 'standard' subfolder and Lite models in the 'lite' "
                      f"subfolder. Each model is a folder containing a {MANIFEST_NAME} manifest.")
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        cl.addWidget(hint)
        btns = QHBoxLayout()
        rescan = QPushButton("Rescan")
        rescan.clicked.connect(self.rescan)
        btns.addWidget(rescan)
        imp = QPushButton("Import Model…")
        imp.setProperty("primary", True)
        imp.clicked.connect(self.import_from_file)
        btns.addWidget(imp)
        btns.addStretch(1)
        cl.addLayout(btns)
        lay.addWidget(c)

        # active edition
        c, cl = card()
        cl.addWidget(heading("Model used by the assistant"))
        self.edition_group = QButtonGroup(self)
        er = QHBoxLayout()
        for ed in ("standard", "lite"):
            rb = QRadioButton(EDITION_INFO[ed][0])
            rb.setChecked(self.config.get("ai.active_edition", "lite") == ed)
            rb.toggled.connect(lambda on, e=ed: on and self._set_edition(e))
            self.edition_group.addButton(rb)
            er.addWidget(rb)
        er.addStretch(1)
        cl.addLayout(er)
        lay.addWidget(c)

        self.cards = {ed: EditionCard(self, ed) for ed in ("standard", "lite")}
        for ed in ("standard", "lite"):
            lay.addWidget(self.cards[ed])

        # compatibility / system
        c, cl = card()
        cl.addWidget(heading("Compatibility"))
        self.system_label = QLabel()
        self.system_label.setWordWrap(True)
        cl.addWidget(self.system_label)
        lay.addWidget(c)
        lay.addStretch(1)
        self.rescan()

    # ------------------------------------------------------------------ helpers
    def assistant_unload(self) -> None:
        if self.unload_hook:
            self.unload_hook()

    def _set_edition(self, edition: str) -> None:
        self.config.set("ai.active_edition", edition)
        self.config.save()
        self.settingChanged.emit("ai.active_edition")
        self.modelsChanged.emit()

    def rescan(self) -> None:
        self.manager.scan(force=True)
        self.dir_edit.setText(str(self.manager.models_dir))
        any_installed = any(self.manager.edition_status(e) is ModelStatus.INSTALLED for e in ("standard", "lite"))
        self.banner.setVisible(not any_installed)
        for c in self.cards.values():
            c.refresh()
        ram = system_ram_mb()
        backends = available_backends()
        lines = [f"Detected memory: {f'{ram:,} MB' if ram else 'unknown'}."]
        if backends:
            lines.append("Inference runtimes in this build: " + ", ".join(
                f"{b.display_name or b.id} {b.version}" for b in backends) + ".")
        else:
            lines.append("This build of TABRIX does not include an inference runtime yet, so installed models can be "
                         "validated but not run. Models will run once a compatible TABRIX runtime is installed.")
        errs = discovery_errors()
        if errs:
            lines.append("Runtime problems: " + "; ".join(errs))
        if self.manager.setup_problems:
            lines.append("Folder problems: " + "; ".join(self.manager.setup_problems))
        self.system_label.setText("\n".join(lines))
        self.modelsChanged.emit()

    def _change_dir(self, configured: Optional[str]) -> None:
        self.assistant_unload()
        new_dir = resolve_models_dir(self.ctx.paths, configured)
        problems = self.manager.set_models_dir(new_dir)
        if problems:
            QMessageBox.warning(self, APP_NAME, "\n".join(problems))
        self.config.set("ai.models_dir", configured)
        self.config.save()
        self.settingChanged.emit("ai.models_dir")
        self.rescan()

    def browse_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose the TABRIX models folder", str(self.manager.models_dir))
        if path:
            self._change_dir(str(Path(path)))

    def reset_folder(self) -> None:
        self._change_dir(None)

    # ------------------------------------------------------------------ import
    def import_from_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Import TABRIX Model", str(Path.home()),
            f"TABRIX model packages (*.tabrixmodel *.zip {MANIFEST_NAME});;All files (*)")
        if path:
            self.import_path(Path(path))

    def import_from_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Select the extracted model folder", str(Path.home()))
        if path:
            self.import_path(Path(path))

    def import_path(self, source: Path) -> Optional[InstalledModel]:
        try:
            manifest = self.manager.inspect_source(source)
        except (ManifestError, OSError) as exc:
            problems = getattr(exc, "problems", [str(exc)])
            QMessageBox.warning(self, APP_NAME, "This is not a valid TABRIX model package.\n\n• " +
                                "\n• ".join(problems))
            return None
        comp = check_compatibility(manifest)
        dest = self.manager.destination_for(manifest)
        msg = (f"Import {manifest.name} {manifest.version}?\n\n"
               f"Edition: {manifest.edition.title()}\nSize: {format_bytes(manifest.total_size)}\n"
               f"Destination: {dest}\n\n")
        msg += "Compatibility: " + ("OK" if comp.can_run else comp.runtime_message)
        if comp.notes:
            msg += "\n" + "\n".join(comp.notes)
        replace = False
        if dest.exists():
            if QMessageBox.question(self, APP_NAME, msg + "\n\nThis version is already installed. Replace it?",
                                    QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
                return None
            replace = True
            self.assistant_unload()
        elif QMessageBox.question(self, APP_NAME, msg, QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return None
        verify = bool(self.config.get("ai.verify_checksums_on_import", True))
        ok, result = run_with_progress(self, "Importing model", lambda progress: self.manager.import_model(
            source, replace=replace, verify_checksums=verify, progress=progress))
        if not ok:
            if isinstance(result, ImportCancelled):
                QMessageBox.information(self, APP_NAME, "Import cancelled. Nothing was installed.")
            else:
                QMessageBox.warning(self, APP_NAME, f"The model could not be imported.\n\n{result}")
            self.rescan()
            return None
        model: InstalledModel = result
        self.config.set(f"ai.selected.{model.edition}", model.key)
        self.config.save()
        self.rescan()
        QMessageBox.information(self, APP_NAME, f"{model.display_name} was imported into the "
                                                f"{model.edition.title()} folder.")
        return model
