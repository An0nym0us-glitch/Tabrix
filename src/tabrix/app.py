"""Application bootstrap."""
from __future__ import annotations

import logging
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path

from tabrix import APP_NAME, APP_TAGLINE, __version__
from tabrix.ai.model_manager import ModelManager
from tabrix.core.config import Config
from tabrix.core.logging_setup import setup_logging
from tabrix.core.paths import AppPaths, ensure_layout, resolve_models_dir, resolve_paths

log = logging.getLogger("tabrix")


@dataclass
class AppContext:
    """Long-lived services shared by windows. Keeps UI code free of global state."""
    paths: AppPaths
    config: Config
    models: ModelManager
    log_file: Path | None


def bootstrap() -> AppContext:
    paths = resolve_paths()
    ensure_layout(paths)
    log_file = setup_logging(paths.logs_dir)
    log.info("Starting %s %s (portable=%s, root=%s)", APP_NAME, __version__, paths.portable, paths.root)
    config = Config(paths.settings_file)
    models = ModelManager(resolve_models_dir(paths, config.get("ai.models_dir")))
    problems = models.ensure_layout()   # creates models/standard and models/lite (empty) if missing
    for p in problems:
        log.error(p)
    return AppContext(paths, config, models, log_file)


def _install_excepthook(ctx: AppContext) -> None:
    def hook(exc_type, exc, tb):
        log.critical("Unhandled exception", exc_info=(exc_type, exc, tb))
        try:
            from PySide6.QtWidgets import QApplication, QMessageBox
            if QApplication.instance() is not None:
                QMessageBox.critical(None, APP_NAME, f"An unexpected error occurred:\n\n{exc}\n\n"
                                                     f"Details were written to the log file:\n{ctx.log_file}")
        except Exception:
            traceback.print_exception(exc_type, exc, tb)
    sys.excepthook = hook


def check_ai(report: Path | None) -> int:
    """``--check-ai [FILE]``: report which local AI runtimes this build can use, without a window.

    Writes to FILE (a windowed Windows build has no console) or to stdout. Exit
    code 0 when at least one runtime is ready. Loads no model.
    """
    from tabrix.ai.runtime.registry import available_backends, discovery_errors
    lines, ready = [f"{APP_NAME} {__version__} — local AI runtimes"], False
    for b in available_backends():
        ok, reason = b.availability()
        ready = ready or ok
        lines.append(f"{b.id}: {'ready' if ok else 'unavailable'} — {reason}")
    if len(lines) == 1:
        lines.append("No runtime is registered.")
    lines += [f"discovery error: {e}" for e in discovery_errors()]
    text = "\n".join(lines) + "\n"
    if report is not None:
        report.write_text(text, encoding="utf-8")
    elif sys.stdout is not None:
        sys.stdout.write(text)
    return 0 if ready else 1


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    if "--check-ai" in argv:
        i = argv.index("--check-ai")
        return check_ai(Path(argv[i + 1]) if i + 1 < len(argv) else None)
    ctx = bootstrap()

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setOrganizationName(APP_NAME)

    from tabrix.ui.icons import app_icon
    from tabrix.ui.main_window import MainWindow

    app.setWindowIcon(app_icon())
    _install_excepthook(ctx)
    files = [a for a in argv[1:] if not a.startswith("-")]
    window = MainWindow(ctx, Path(files[0]) if files else None)
    window.show()
    log.info("%s — %s", APP_NAME, APP_TAGLINE)
    code = app.exec()
    ctx.config.save()
    log.info("Exiting with code %s", code)
    return code


if __name__ == "__main__":
    sys.exit(main())
