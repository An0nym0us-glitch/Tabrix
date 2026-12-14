"""Format registry: one entry point for opening and saving documents."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from tabrix.engine.document import Document

from .csv_io import read_csv, write_csv
from .xlsx_io import read_xlsx, write_xlsx

log = logging.getLogger(__name__)


class FileFormatError(Exception):
    """A file could not be opened or saved; the message is shown to the user."""


@dataclass(frozen=True)
class FileFormat:
    key: str
    label: str
    extensions: tuple[str, ...]
    can_read: bool
    can_write: bool


FORMATS = [
    FileFormat("xlsx", "Excel Workbook", (".xlsx",), True, True),
    FileFormat("xlsm", "Excel Macro-Enabled Workbook (macros are not kept)", (".xlsm",), True, False),
    FileFormat("csv", "CSV (Comma delimited)", (".csv",), True, True),
    FileFormat("tsv", "Text (Tab delimited)", (".tsv", ".txt", ".tab"), True, True),
]


def format_for(path: Path) -> Optional[FileFormat]:
    ext = path.suffix.lower()
    return next((f for f in FORMATS if ext in f.extensions), None)


def open_filter() -> str:
    all_ext = " ".join(f"*{e}" for f in FORMATS if f.can_read for e in f.extensions)
    parts = [f"All Supported Files ({all_ext})"]
    parts += [f"{f.label} ({' '.join('*' + e for e in f.extensions)})" for f in FORMATS if f.can_read]
    return ";;".join(parts + ["All Files (*)"])


def save_filter() -> str:
    return ";;".join(f"{f.label} ({' '.join('*' + e for e in f.extensions)})" for f in FORMATS if f.can_write)


def open_document(path: Path) -> Document:
    path = Path(path)
    fmt = format_for(path)
    if not path.exists():
        raise FileFormatError(f"The file '{path}' does not exist.")
    if fmt is None:
        if path.suffix.lower() == ".xls":
            raise FileFormatError("The legacy Excel 97-2003 format (.xls) is not supported. "
                                  "Please save it as .xlsx in another application first.")
        raise FileFormatError(f"TABRIX cannot open files of type '{path.suffix or 'unknown'}'.")
    try:
        if fmt.key in ("xlsx", "xlsm"):
            wb, warnings = read_xlsx(path)
        else:
            wb, warnings = read_csv(path, "\t" if fmt.key == "tsv" else None)
    except FileFormatError:
        raise
    except PermissionError as exc:
        raise FileFormatError(f"Permission denied while opening '{path.name}'. "
                              f"The file may be open in another program.") from exc
    except Exception as exc:
        log.exception("Failed to open %s", path)
        raise FileFormatError(f"'{path.name}' could not be opened. It may be damaged or not a valid "
                              f"{fmt.label} file.\n\nDetails: {exc}") from exc
    doc = Document(wb, path)
    doc.file_format = fmt.key if fmt.can_write else "xlsx"
    if not fmt.can_write:
        doc.path = path.with_suffix(".xlsx")  # Save will not overwrite the macro-enabled original
        warnings.append(f"Saving will create '{doc.path.name}'.")
    doc.load_warnings = warnings
    return doc


def save_document(doc: Document, path: Path, active_sheet_index: int = 0) -> list[str]:
    path = Path(path)
    fmt = format_for(path)
    if fmt is None or not fmt.can_write:
        raise FileFormatError(f"TABRIX cannot save files of type '{path.suffix or 'unknown'}'.")
    try:
        if fmt.key == "xlsx":
            warnings = write_xlsx(doc.wb, path)
        else:
            sheet = doc.wb.sheets[max(0, min(active_sheet_index, len(doc.wb.sheets) - 1))]
            warnings = write_csv(sheet, path, "\t" if fmt.key == "tsv" else ",")
    except PermissionError as exc:
        raise FileFormatError(f"Permission denied while saving '{path.name}'. The file may be open in "
                              f"another program, or the folder may be read-only.") from exc
    except OSError as exc:
        log.exception("Failed to save %s", path)
        raise FileFormatError(f"'{path.name}' could not be saved: {exc}") from exc
    doc.mark_saved(path, fmt.key)
    log.info("Saved %s as %s", path, fmt.key)
    return warnings
