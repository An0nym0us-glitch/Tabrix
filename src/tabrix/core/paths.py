"""Filesystem locations used by TABRIX.

No absolute paths are hard-coded. Locations are resolved in this order:

1. ``TABRIX_HOME`` environment variable (explicit override, used by tests and
   for fully portable deployments).
2. *Portable mode*: if the application directory is writable (a source
   checkout, a USB stick, an unpacked zip) the ``config``, ``data`` and
   ``models`` folders live next to the application.
3. *Installed mode*: if the application directory is read-only (e.g. installed
   under ``C:\\Program Files``) everything goes to the per-user data directory:
   ``%LOCALAPPDATA%\\TABRIX`` on Windows, ``~/Library/Application Support/TABRIX``
   on macOS and ``$XDG_DATA_HOME/tabrix`` (``~/.local/share/tabrix``) elsewhere.

The model directory can additionally be overridden by the user in
Settings → AI Models; that value is stored in the configuration and resolved
by :func:`resolve_models_dir`.
"""
from __future__ import annotations

import logging
import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

MODEL_EDITIONS = ("standard", "lite")


def app_root() -> Path:
    """Directory that contains the application (or the source checkout root)."""
    if getattr(sys, "frozen", False):  # PyInstaller / similar bundles
        return Path(sys.executable).resolve().parent
    # src/tabrix/core/paths.py -> repository root is three levels above "tabrix"
    return Path(__file__).resolve().parents[3]


def assets_dir() -> Path:
    """Read-only bundled assets (icons, branding)."""
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        return Path(bundle) / "assets"
    return app_root() / "assets"


def _is_writable_dir(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path, prefix=".tabrix-write-test-", delete=True):
            pass
        return True
    except OSError:
        return False


def user_data_root() -> Path:
    """Per-user writable directory used when the app directory is read-only."""
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        root = Path(base) if base else Path.home() / "AppData" / "Local"
        return root / "TABRIX"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "TABRIX"
    base = os.environ.get("XDG_DATA_HOME")
    return (Path(base) if base else Path.home() / ".local" / "share") / "tabrix"


@dataclass(frozen=True)
class AppPaths:
    root: Path          # base for config/data/models
    config_dir: Path
    data_dir: Path
    logs_dir: Path
    default_models_dir: Path
    portable: bool

    @property
    def settings_file(self) -> Path:
        return self.config_dir / "settings.json"


def resolve_paths() -> AppPaths:
    override = os.environ.get("TABRIX_HOME")
    if override:
        root = Path(override).expanduser().resolve()
        portable = True
    else:
        candidate = app_root()
        portable = _is_writable_dir(candidate / "data")
        root = candidate if portable else user_data_root()
    return AppPaths(
        root=root,
        config_dir=root / "config",
        data_dir=root / "data",
        logs_dir=root / "data" / "logs",
        default_models_dir=root / "models",
        portable=portable,
    )


def resolve_models_dir(paths: AppPaths, configured: str | None) -> Path:
    """Return the model directory: the user's configured one, or the default."""
    if configured:
        p = Path(os.path.expandvars(configured)).expanduser()
        if not p.is_absolute():
            p = paths.root / p
        return p
    return paths.default_models_dir


def ensure_models_layout(models_dir: Path) -> list[str]:
    """Create ``models/standard`` and ``models/lite`` if missing.

    Only directories are created; no files are ever written here by setup.
    Returns a list of human-readable problems (empty on success).
    """
    problems: list[str] = []
    for edition in MODEL_EDITIONS:
        target = models_dir / edition
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            problems.append(f"Cannot create model folder '{target}': {exc}")
            log.error("Cannot create model folder %s: %s", target, exc)
    return problems


def ensure_layout(paths: AppPaths) -> None:
    """Create the standard directory layout on first launch."""
    for d in (paths.config_dir, paths.data_dir, paths.logs_dir):
        d.mkdir(parents=True, exist_ok=True)
