"""Detect, validate, import and remove locally installed TABRIX models.

Layout on disk (the models directory is configurable)::

    models/
      standard/
        <package folder>/tabrix-model.json + files
      lite/
        <package folder>/tabrix-model.json + files

TABRIX never downloads models and never writes anything into these folders
except when the user explicitly imports or removes a model.
"""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
import sys
import uuid
import zipfile
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path, PurePosixPath
from typing import Callable, Optional

from tabrix import __version__ as APP_VERSION
from tabrix.core.paths import MODEL_EDITIONS, ensure_models_layout

from .manifest import MANIFEST_NAME, Manifest, ManifestError, load_manifest, parse_version
from .runtime.registry import get_backend

log = logging.getLogger(__name__)

ARCHIVE_SUFFIXES = (".zip", ".tabrixmodel")
NO_MODEL_MESSAGE = ("No AI model installed. Download a compatible TABRIX model from our official website "
                    "and import it here.")


class ModelStatus(str, Enum):
    INSTALLED = "Installed"
    NOT_INSTALLED = "Not Installed"
    INVALID = "Invalid"


@dataclass
class Compatibility:
    runtime_available: bool
    runtime_message: str
    app_version_ok: bool = True
    ram_ok: Optional[bool] = None      # None = unknown
    system_ram_mb: Optional[int] = None
    notes: list[str] = field(default_factory=list)

    @property
    def can_run(self) -> bool:
        return self.runtime_available and self.app_version_ok


@dataclass
class InstalledModel:
    folder: Path
    edition: str
    status: ModelStatus
    manifest: Optional[Manifest] = None
    problems: list[str] = field(default_factory=list)
    compatibility: Optional[Compatibility] = None

    @property
    def key(self) -> str:
        """Stable identifier stored in settings: the folder name inside the edition folder."""
        return self.folder.name

    @property
    def display_name(self) -> str:
        if self.manifest:
            return f"{self.manifest.name} {self.manifest.version}"
        return self.folder.name

    @property
    def usable(self) -> bool:
        return self.status is ModelStatus.INSTALLED and self.compatibility is not None and self.compatibility.can_run


class ImportCancelled(Exception):
    pass


class ModelImportError(Exception):
    """Import failed; the message is shown to the user."""


ProgressFn = Callable[[int, int, str], bool]  # (done_bytes, total_bytes, message) -> keep_going


# --------------------------------------------------------------------------- system information

def system_ram_mb() -> Optional[int]:
    """Total physical memory in MB, without third-party packages. None if unknown."""
    try:
        if sys.platform.startswith("win"):
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]
            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return int(stat.ullTotalPhys // (1024 * 1024))
            return None
        if sys.platform == "darwin":
            import subprocess
            out = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=2)
            return int(out.stdout.strip()) // (1024 * 1024)
        with open("/proc/meminfo", "r", encoding="ascii") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) // 1024
    except Exception:
        log.debug("Could not determine system RAM", exc_info=True)
    return None


def format_bytes(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"


# --------------------------------------------------------------------------- validation

def check_compatibility(manifest: Manifest) -> Compatibility:
    backend = get_backend(manifest.runtime_id)
    if backend is None:
        comp = Compatibility(False, f"The inference runtime '{manifest.runtime_id}' required by this model is not "
                                    f"included in this version of TABRIX.")
    else:
        ok, reason = backend.availability()
        msg = reason or f"Runtime '{backend.display_name or backend.id}' {backend.version}"
        if ok and manifest.runtime_min_version and parse_version(backend.version) < parse_version(
                manifest.runtime_min_version):
            ok, msg = False, (f"This model needs runtime '{backend.id}' {manifest.runtime_min_version} or newer; "
                              f"this TABRIX has {backend.version}.")
        comp = Compatibility(ok, msg)
    if manifest.min_app_version and parse_version(APP_VERSION) < parse_version(manifest.min_app_version):
        comp.app_version_ok = False
        comp.notes.append(f"Requires TABRIX {manifest.min_app_version} or newer (this is {APP_VERSION}).")
    ram = system_ram_mb()
    comp.system_ram_mb = ram
    if manifest.min_ram_mb and ram is not None:
        comp.ram_ok = ram >= manifest.min_ram_mb
        if not comp.ram_ok:
            comp.notes.append(f"Recommended memory is {manifest.min_ram_mb} MB; this computer has {ram} MB. "
                              f"The model may run slowly or fail to load.")
    if manifest.edition == "lite" and not manifest.cpu_only:
        comp.notes.append("Lite models are expected to support CPU-only inference.")
    return comp


def validate_package(folder: Path, expected_edition: Optional[str] = None, verify_checksums: bool = False,
                     progress: Optional[ProgressFn] = None) -> tuple[Optional[Manifest], list[str]]:
    """Check a package folder. Returns (manifest or None, problems). No problems = valid."""
    try:
        manifest = load_manifest(folder / MANIFEST_NAME)
    except ManifestError as exc:
        return None, list(exc.problems)
    problems: list[str] = []
    if expected_edition and manifest.edition != expected_edition:
        problems.append(f"This is a TABRIX {manifest.edition.title()} model but it is in the "
                        f"'{expected_edition}' folder. Move it to the '{manifest.edition}' folder or re-import it.")
    root = folder.resolve()
    total = manifest.total_size
    done = 0
    for mf in manifest.files:
        target = (folder / PurePosixPath(mf.path)).resolve()
        if root not in target.parents:
            problems.append(f"'{mf.path}' points outside the model folder.")
            continue
        if not target.is_file():
            problems.append(f"Missing model file: {mf.path}")
            continue
        size = target.stat().st_size
        if mf.size is not None and size != mf.size:
            problems.append(f"'{mf.path}' has the wrong size ({format_bytes(size)}, expected "
                            f"{format_bytes(mf.size)}). The download may be incomplete.")
            continue
        if verify_checksums and mf.sha256:
            h = hashlib.sha256()
            with open(target, "rb") as fh:
                while True:
                    chunk = fh.read(4 * 1024 * 1024)
                    if not chunk:
                        break
                    h.update(chunk)
                    done += len(chunk)
                    if progress and not progress(done, total, f"Verifying {mf.path}"):
                        raise ImportCancelled()
            if h.hexdigest() != mf.sha256:
                problems.append(f"'{mf.path}' failed checksum verification. The file is damaged or has been "
                                f"modified; download the model again.")
    return manifest, problems


# --------------------------------------------------------------------------- manager

class ModelManager:
    """Owns the models directory. Independent of the spreadsheet and of the UI."""

    def __init__(self, models_dir: Path):
        self.models_dir = Path(models_dir)
        self.setup_problems: list[str] = []
        self._cache: Optional[list[InstalledModel]] = None

    # ------------------------------------------------------------------ directory
    def ensure_layout(self) -> list[str]:
        self.setup_problems = ensure_models_layout(self.models_dir)
        return self.setup_problems

    def set_models_dir(self, path: Path) -> list[str]:
        self.models_dir = Path(path)
        self._cache = None
        return self.ensure_layout()

    def edition_dir(self, edition: str) -> Path:
        if edition not in MODEL_EDITIONS:
            raise ValueError(f"Unknown edition {edition!r}")
        return self.models_dir / edition

    # ------------------------------------------------------------------ detection
    def scan(self, force: bool = True) -> list[InstalledModel]:
        if self._cache is not None and not force:
            return self._cache
        found: list[InstalledModel] = []
        for edition in MODEL_EDITIONS:
            found.extend(self._scan_edition(edition))
        self._cache = found
        return found

    def _scan_edition(self, edition: str) -> list[InstalledModel]:
        base = self.edition_dir(edition)
        out: list[InstalledModel] = []
        if not base.is_dir():
            return out
        if (base / MANIFEST_NAME).is_file():  # a package unpacked directly into the edition folder
            out.append(self._inspect(base, edition))
        try:
            entries = sorted(base.iterdir(), key=lambda p: p.name.lower())
        except OSError as exc:
            log.error("Cannot list %s: %s", base, exc)
            return out
        for entry in entries:
            if entry.name.startswith("."):
                continue  # hidden files and in-progress imports
            if entry.is_dir():
                out.append(self._inspect(entry, edition))
            elif entry.is_file() and entry.name != MANIFEST_NAME and not (base / MANIFEST_NAME).is_file():
                hint = (" It looks like a model archive: use Import Model to install it."
                        if entry.suffix.lower() in ARCHIVE_SUFFIXES else
                        f" Model files must be inside a package folder with a {MANIFEST_NAME} manifest.")
                out.append(InstalledModel(entry, edition, ModelStatus.INVALID,
                                          problems=[f"'{entry.name}' is not a TABRIX model package.{hint}"]))
        return out

    def _inspect(self, folder: Path, edition: str) -> InstalledModel:
        manifest, problems = validate_package(folder, expected_edition=edition)
        if manifest is None or problems:
            return InstalledModel(folder, edition, ModelStatus.INVALID, manifest, problems)
        return InstalledModel(folder, edition, ModelStatus.INSTALLED, manifest, [], check_compatibility(manifest))

    def models(self, edition: str, valid_only: bool = False) -> list[InstalledModel]:
        items = [m for m in self.scan(force=False) if m.edition == edition]
        return [m for m in items if m.status is ModelStatus.INSTALLED] if valid_only else items

    def edition_status(self, edition: str) -> ModelStatus:
        items = self.models(edition)
        if any(m.status is ModelStatus.INSTALLED for m in items):
            return ModelStatus.INSTALLED
        return ModelStatus.INVALID if items else ModelStatus.NOT_INSTALLED

    def resolve_selected(self, edition: str, selected_key: Optional[str]) -> Optional[InstalledModel]:
        """The selected valid model of an edition, falling back to the newest valid one."""
        valid = self.models(edition, valid_only=True)
        for m in valid:
            if m.key == selected_key:
                return m
        if not valid:
            return None
        return max(valid, key=lambda m: parse_version(m.manifest.version))

    # ------------------------------------------------------------------ import
    def inspect_source(self, source: Path) -> Manifest:
        """Read the manifest of a folder/archive the user picked, without copying anything."""
        source = Path(source)
        if source.is_file() and source.name == MANIFEST_NAME:
            source = source.parent
        if source.is_dir():
            return load_manifest(source / MANIFEST_NAME)
        if source.is_file() and (source.suffix.lower() in ARCHIVE_SUFFIXES or zipfile.is_zipfile(source)):
            with zipfile.ZipFile(source) as zf:
                prefix = self._archive_prefix(zf)
                import json
                try:
                    data = json.loads(zf.read(prefix + MANIFEST_NAME).decode("utf-8"))
                except (KeyError, ValueError, UnicodeDecodeError) as exc:
                    raise ManifestError([f"The archive does not contain a valid {MANIFEST_NAME}: {exc}"])
            from .manifest import parse_manifest
            return parse_manifest(data)
        raise ManifestError([f"'{source.name}' is not a TABRIX model package. Select the downloaded .tabrixmodel/"
                             f".zip file, the extracted folder, or its {MANIFEST_NAME} file."])

    @staticmethod
    def _archive_prefix(zf: zipfile.ZipFile) -> str:
        names = [n for n in zf.namelist() if not n.endswith("/")]
        if MANIFEST_NAME in names:
            return ""
        candidates = [n[: -len(MANIFEST_NAME)] for n in names if n.endswith("/" + MANIFEST_NAME) and n.count("/") == 1]
        if len(candidates) == 1:
            return candidates[0]
        raise ManifestError([f"The archive does not contain a {MANIFEST_NAME} manifest at its top level."])

    def destination_for(self, manifest: Manifest) -> Path:
        return self.edition_dir(manifest.edition) / f"{manifest.id}-{manifest.version}"

    def import_model(self, source: Path, replace: bool = False, verify_checksums: bool = True,
                     progress: Optional[ProgressFn] = None) -> InstalledModel:
        """Copy a model package into the models directory and validate it.

        The package is first copied into a hidden staging folder and only moved
        into place once it has been fully validated, so a failed or cancelled
        import never leaves a half-installed model behind.
        """
        source = Path(source)
        if source.is_file() and source.name == MANIFEST_NAME:
            source = source.parent
        try:
            manifest = self.inspect_source(source)
        except ManifestError as exc:
            raise ModelImportError("This is not a valid TABRIX model package:\n• " + "\n• ".join(exc.problems))
        self.ensure_layout()
        dest = self.destination_for(manifest)
        try:
            if source.resolve() == dest.resolve():
                raise ModelImportError("This model is already installed in the models folder.")
        except OSError:
            pass
        if dest.exists() and not replace:
            raise ModelImportError(f"{manifest.name} {manifest.version} is already installed.")
        free = shutil.disk_usage(dest.parent).free
        if manifest.total_size and free < manifest.total_size + 50 * 1024 * 1024:
            raise ModelImportError(f"Not enough disk space: the model needs {format_bytes(manifest.total_size)}, "
                                   f"{format_bytes(free)} is available in {dest.parent}.")
        staging = dest.parent / f".importing-{uuid.uuid4().hex[:8]}"
        try:
            staging.mkdir(parents=True)
            if source.is_dir():
                self._copy_folder(source, staging, manifest, progress)
            else:
                self._extract_archive(source, staging, manifest, progress)
            _, problems = validate_package(staging, manifest.edition, verify_checksums, progress)
            if problems:
                raise ModelImportError("The model package failed validation:\n• " + "\n• ".join(problems))
            if dest.exists():
                self._safe_rmtree(dest)
            os.replace(staging, dest)
        except ImportCancelled:
            self._safe_rmtree(staging)
            raise
        except ModelImportError:
            self._safe_rmtree(staging)
            raise
        except OSError as exc:
            self._safe_rmtree(staging)
            log.exception("Model import failed")
            raise ModelImportError(f"The model could not be copied: {exc}")
        log.info("Imported model %s %s into %s", manifest.id, manifest.version, dest)
        self._cache = None
        return self._inspect(dest, manifest.edition)

    def _copy_folder(self, src: Path, dst: Path, manifest: Manifest, progress: Optional[ProgressFn]) -> None:
        total = manifest.total_size or 1
        done = 0
        wanted = [MANIFEST_NAME] + [f.path for f in manifest.files]
        for rel in wanted:
            s = src / PurePosixPath(rel)
            d = dst / PurePosixPath(rel)
            if not s.is_file():
                raise ModelImportError(f"The package is missing '{rel}'.")
            d.parent.mkdir(parents=True, exist_ok=True)
            with open(s, "rb") as fi, open(d, "wb") as fo:
                while True:
                    chunk = fi.read(4 * 1024 * 1024)
                    if not chunk:
                        break
                    fo.write(chunk)
                    done += len(chunk)
                    if progress and not progress(done, total, f"Copying {rel}"):
                        raise ImportCancelled()
            shutil.copystat(s, d, follow_symlinks=True)

    def _extract_archive(self, src: Path, dst: Path, manifest: Manifest, progress: Optional[ProgressFn]) -> None:
        total = manifest.total_size or 1
        done = 0
        with zipfile.ZipFile(src) as zf:
            prefix = self._archive_prefix(zf)
            wanted = {MANIFEST_NAME} | {f.path for f in manifest.files}
            root = dst.resolve()
            for rel in sorted(wanted):
                try:
                    info = zf.getinfo(prefix + rel)
                except KeyError:
                    raise ModelImportError(f"The archive is missing '{rel}'.")
                target = (dst / PurePosixPath(rel)).resolve()
                if root not in target.parents:
                    raise ModelImportError(f"Unsafe path in archive: {rel}")
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as fi, open(target, "wb") as fo:
                    while True:
                        chunk = fi.read(4 * 1024 * 1024)
                        if not chunk:
                            break
                        fo.write(chunk)
                        done += len(chunk)
                        if progress and not progress(done, total, f"Extracting {rel}"):
                            raise ImportCancelled()

    # ------------------------------------------------------------------ removal
    def _inside_models_dir(self, path: Path) -> bool:
        try:
            root = self.models_dir.resolve()
            p = path.resolve()
        except OSError:
            return False
        return p != root and root in p.parents and p not in {(root / e).resolve() for e in MODEL_EDITIONS}

    def _safe_rmtree(self, path: Path) -> None:
        if path.exists() and self._inside_models_dir(path):
            shutil.rmtree(path, ignore_errors=True)

    def remove_model(self, model: InstalledModel) -> None:
        """Delete an installed model package (or a stray file) from the models directory."""
        path = model.folder
        if path.resolve() == self.edition_dir(model.edition).resolve():
            # package unpacked directly into the edition folder: remove only its listed files
            files = [MANIFEST_NAME] + ([f.path for f in model.manifest.files] if model.manifest else [])
            for rel in files:
                p = path / PurePosixPath(rel)
                if p.is_file() and self._inside_models_dir(p):
                    p.unlink()
        elif not self._inside_models_dir(path):
            raise ModelImportError("Only models inside the TABRIX models folder can be removed.")
        elif path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
        log.info("Removed model %s", path)
        self._cache = None
