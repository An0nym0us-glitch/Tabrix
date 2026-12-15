"""CSV / TSV import and export."""
from __future__ import annotations

import csv
import io
from pathlib import Path

from tabrix.engine.numfmt import format_value, parse_input
from tabrix.engine.sheet import Cell, Sheet
from tabrix.engine.style import DEFAULT_STYLE
from tabrix.engine.workbook import Workbook


def _decode(raw: bytes) -> str:
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def read_csv(path: Path, delimiter: str | None = None) -> tuple[Workbook, list[str]]:
    text = _decode(path.read_bytes())
    if delimiter is None:
        if path.suffix.lower() in (".tsv", ".tab"):
            delimiter = "\t"
        else:
            try:
                delimiter = csv.Sniffer().sniff(text[:20000], delimiters=",;\t|").delimiter
            except csv.Error:
                delimiter = ","
    name = path.stem[:31] or "Sheet1"
    for ch in '\\/?*[]:':
        name = name.replace(ch, "_")
    name = name.strip("'") or "Sheet1"
    wb = Workbook([name])
    sheet = wb.sheets[0]
    for r, row in enumerate(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)):
        for c, raw in enumerate(row):
            if raw == "":
                continue
            p = parse_input(raw)
            if p.kind == "formula":
                cell = Cell(formula=p.formula)  # Excel evaluates formulas found in CSV files too
            elif p.kind in ("number", "bool", "error"):
                style = DEFAULT_STYLE.with_(number_format=p.number_format) if p.number_format else DEFAULT_STYLE
                cell = Cell(value=p.value, style=style)
            else:
                cell = Cell(value=p.value)
            sheet.put(r, c, cell)
    wb.rebuild()
    return wb, []


def write_csv(sheet: Sheet, path: Path, delimiter: str = ",") -> list[str]:
    """Write the sheet's displayed values (as Excel does). Only one sheet can be saved."""
    used = sheet.used_range()
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=delimiter, lineterminator="\r\n")
    if used is not None:
        for r in range(0, used.r2 + 1):
            row = []
            for c in range(0, used.c2 + 1):
                cell = sheet.get(r, c)
                row.append("" if cell is None else format_value(cell.value, cell.style.number_format).text)
            writer.writerow(row)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(buf.getvalue().encode("utf-8-sig"))  # bytes: no newline translation on Windows
    tmp.replace(path)
    return [f"Only the active sheet '{sheet.name}' was saved. CSV files cannot store formatting, formulas or "
            f"multiple sheets."]
