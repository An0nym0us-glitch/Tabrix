"""TABRIX model package manifest (``tabrix-model.json``).

A TABRIX model package is a folder (or a .zip / .tabrixmodel archive of that
folder) that contains a ``tabrix-model.json`` manifest plus the files it
lists. The manifest is what lets TABRIX validate a model *without* knowing the
weight format: the format itself is the business of the inference runtime
named in ``runtime.id``.

See docs/MODEL_PACKAGE_FORMAT.md for the full specification.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Optional

MANIFEST_NAME = "tabrix-model.json"
FORMAT_ID = "tabrix-model"
SUPPORTED_FORMAT_VERSIONS = (1,)
EDITIONS = ("standard", "lite")

KNOWN_CAPABILITIES = (
    "formula_generation", "formula_explanation", "formula_debugging", "sheet_qa", "sheet_actions", "chat",
)

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_VERSION_RE = re.compile(r"^\d+(\.\d+){0,3}([.-][A-Za-z0-9.]+)?$")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


class ManifestError(ValueError):
    """The manifest is missing, unreadable or does not follow the specification."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class ModelFile:
    path: str               # relative POSIX path inside the package
    size: Optional[int]     # bytes
    sha256: Optional[str]


@dataclass(frozen=True)
class Manifest:
    id: str
    name: str
    edition: str
    version: str
    runtime_id: str
    runtime_min_version: Optional[str]
    files: tuple[ModelFile, ...]
    format_version: int = 1
    description: str = ""
    publisher: str = ""
    license: str = ""
    context_length: Optional[int] = None
    parameters: Optional[str] = None           # human-readable size, e.g. "1.1B"
    quantization: Optional[str] = None
    min_ram_mb: Optional[int] = None
    min_app_version: Optional[str] = None
    cpu_only: bool = False
    capabilities: tuple[str, ...] = ()
    runtime_options: dict[str, Any] = field(default_factory=dict)  # passed to the runtime untouched
    raw: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)

    @property
    def total_size(self) -> int:
        return sum(f.size or 0 for f in self.files)


def parse_version(v: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", v.split("-")[0])
    return tuple(int(n) for n in nums[:4]) or (0,)


def _safe_relpath(p: str) -> bool:
    if not p or p.startswith(("/", "\\")) or ":" in p or "\\" in p:
        return False
    parts = PurePosixPath(p).parts
    return all(part not in ("..", "") for part in parts) and not p.endswith("/")


def parse_manifest(data: Any) -> Manifest:
    """Validate a decoded manifest. Raises ManifestError listing every problem found."""
    problems: list[str] = []
    if not isinstance(data, dict):
        raise ManifestError(["The manifest must be a JSON object."])

    def req_str(key: str) -> str:
        v = data.get(key)
        if not isinstance(v, str) or not v.strip():
            problems.append(f"'{key}' is required and must be a non-empty string.")
            return ""
        return v.strip()

    if data.get("format") != FORMAT_ID:
        problems.append(f"'format' must be \"{FORMAT_ID}\".")
    fv = data.get("format_version")
    if fv not in SUPPORTED_FORMAT_VERSIONS:
        problems.append(f"Unsupported 'format_version' {fv!r}; this version of TABRIX supports "
                        f"{', '.join(map(str, SUPPORTED_FORMAT_VERSIONS))}.")
    mid = req_str("id")
    if mid and not _ID_RE.match(mid):
        problems.append("'id' may only contain lowercase letters, digits, '.', '_' and '-' (max 64 characters).")
    name = req_str("name")
    edition = req_str("edition").lower()
    if edition and edition not in EDITIONS:
        problems.append(f"'edition' must be one of: {', '.join(EDITIONS)}.")
    version = req_str("version")
    if version and not _VERSION_RE.match(version):
        problems.append("'version' must look like 1.0.0.")

    runtime = data.get("runtime")
    runtime_id, runtime_min = "", None
    if not isinstance(runtime, dict) or not isinstance(runtime.get("id"), str) or not runtime["id"].strip():
        problems.append("'runtime.id' is required: it names the inference runtime that can load this model.")
    else:
        runtime_id = runtime["id"].strip()
        rmv = runtime.get("min_version")
        if rmv is not None and not isinstance(rmv, str):
            problems.append("'runtime.min_version' must be a string.")
        runtime_min = rmv if isinstance(rmv, str) else None

    files: list[ModelFile] = []
    raw_files = data.get("files")
    if not isinstance(raw_files, list) or not raw_files:
        problems.append("'files' must list at least one model file.")
    else:
        seen = set()
        for i, f in enumerate(raw_files):
            if not isinstance(f, dict) or not isinstance(f.get("path"), str):
                problems.append(f"files[{i}] must be an object with a 'path'.")
                continue
            p = f["path"]
            if not _safe_relpath(p):
                problems.append(f"files[{i}].path '{p}' must be a relative path inside the package.")
                continue
            if p.lower() in seen:
                problems.append(f"files[{i}].path '{p}' is listed twice.")
            seen.add(p.lower())
            size = f.get("size")
            if size is not None and (not isinstance(size, int) or isinstance(size, bool) or size < 0):
                problems.append(f"files[{i}].size must be a non-negative integer (bytes).")
                size = None
            sha = f.get("sha256")
            if sha is not None and (not isinstance(sha, str) or not _SHA256_RE.match(sha)):
                problems.append(f"files[{i}].sha256 must be a 64-character hexadecimal string.")
                sha = None
            files.append(ModelFile(p, size, sha.lower() if sha else None))

    req = data.get("requirements") or {}
    if not isinstance(req, dict):
        problems.append("'requirements' must be an object.")
        req = {}
    min_ram = req.get("min_ram_mb")
    if min_ram is not None and (not isinstance(min_ram, int) or isinstance(min_ram, bool) or min_ram <= 0):
        problems.append("'requirements.min_ram_mb' must be a positive integer.")
        min_ram = None
    ctx = data.get("context_length")
    if ctx is not None and (not isinstance(ctx, int) or isinstance(ctx, bool) or ctx <= 0):
        problems.append("'context_length' must be a positive integer.")
        ctx = None
    caps = data.get("capabilities") or []
    if not isinstance(caps, list) or not all(isinstance(c, str) for c in caps):
        problems.append("'capabilities' must be a list of strings.")
        caps = []
    opts = data.get("runtime_options") or {}
    if not isinstance(opts, dict):
        problems.append("'runtime_options' must be an object.")
        opts = {}

    if problems:
        raise ManifestError(problems)
    return Manifest(
        id=mid, name=name, edition=edition, version=version, runtime_id=runtime_id,
        runtime_min_version=runtime_min, files=tuple(files), format_version=fv,
        description=str(data.get("description") or ""), publisher=str(data.get("publisher") or ""),
        license=str(data.get("license") or ""), context_length=ctx,
        parameters=str(data["parameters"]) if data.get("parameters") is not None else None,
        quantization=str(data["quantization"]) if data.get("quantization") is not None else None,
        min_ram_mb=min_ram,
        min_app_version=str(req["min_app_version"]) if req.get("min_app_version") is not None else None,
        cpu_only=bool(req.get("cpu_only", False)), capabilities=tuple(caps), runtime_options=dict(opts), raw=data,
    )


def load_manifest(path: Path) -> Manifest:
    try:
        size = path.stat().st_size
        if size > 1_000_000:
            raise ManifestError([f"{MANIFEST_NAME} is unexpectedly large ({size} bytes)."])
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        raise ManifestError([f"No {MANIFEST_NAME} manifest found."])
    except (OSError, UnicodeDecodeError) as exc:
        raise ManifestError([f"Could not read {MANIFEST_NAME}: {exc}"])
    except json.JSONDecodeError as exc:
        raise ManifestError([f"{MANIFEST_NAME} is not valid JSON (line {exc.lineno}, column {exc.colno})."])
    return parse_manifest(data)
