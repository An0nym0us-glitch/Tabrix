"""Read and write Office Open XML workbooks (.xlsx / .xlsm) with openpyxl."""
from __future__ import annotations

import colorsys
import datetime as _dt
import logging
from pathlib import Path
from typing import Any, Optional

import openpyxl
from openpyxl.cell.cell import MergedCell
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.styles.colors import COLOR_INDEX
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.formula import ArrayFormula

from tabrix import APP_NAME
from tabrix.engine.address import CellRange
from tabrix.engine.formula.values import ALL_ERRORS, ErrorValue, date_to_serial
from tabrix.engine.sheet import DEFAULT_COL_WIDTH, DEFAULT_ROW_HEIGHT, Cell, Sheet
from tabrix.engine.style import DEFAULT_STYLE, BorderSide, CellStyle, intern_style
from tabrix.engine.workbook import Workbook

from .xlsx_charts import read_chart, write_chart

log = logging.getLogger(__name__)

# Default Office theme colours (lt1, dk1, lt2, dk2, accent1..6, hlink, folHlink) — index order used by SpreadsheetML.
_THEME = ["FFFFFF", "000000", "E8E8E8", "0E2841", "156082", "E97132", "196B24", "0F9ED5", "A02B93", "4EA72E",
          "467886", "96607D"]


def _px_from_chars(width_chars: float) -> int:
    return max(0, int(round(width_chars * 7 + 5)))


def _chars_from_px(px: int) -> float:
    return round(max(0.0, (px - 5) / 7), 2)


def _px_from_points(pt: float) -> int:
    return max(0, int(round(pt * 96 / 72)))


def _points_from_px(px: int) -> float:
    return round(px * 72 / 96, 2)


def _apply_tint(hex6: str, tint: float) -> str:
    if not tint:
        return hex6
    r, g, b = (int(hex6[i:i + 2], 16) / 255 for i in (0, 2, 4))
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    l = l * (1 + tint) if tint < 0 else l * (1 - tint) + tint
    r, g, b = colorsys.hls_to_rgb(h, max(0, min(1, l)), s)
    return "".join(f"{int(round(v * 255)):02X}" for v in (r, g, b))


def _color(c: Any) -> Optional[str]:
    """openpyxl Color -> '#RRGGBB' (None for automatic / unknown)."""
    if c is None:
        return None
    try:
        kind = c.type
        if kind == "rgb" and isinstance(c.rgb, str):
            rgb = c.rgb[-6:]
            if len(c.rgb) == 8 and c.rgb[:2] == "00" and rgb == "000000":
                return None  # openpyxl's "unset" placeholder
            return "#" + rgb.upper()
        if kind == "indexed" and c.indexed is not None:
            if c.indexed in (64, 65):  # system foreground/background
                return None
            if 0 <= c.indexed < len(COLOR_INDEX):
                return "#" + COLOR_INDEX[c.indexed][-6:].upper()
        if kind == "theme" and c.theme is not None and 0 <= c.theme < len(_THEME):
            return "#" + _apply_tint(_THEME[c.theme], c.tint or 0.0)
    except (AttributeError, TypeError, ValueError):
        pass
    return None


def _border(side: Optional[Side]) -> Optional[BorderSide]:
    if side is None or side.style is None:
        return None
    style = side.style
    mapped = {"hair": "thin", "mediumDashed": "dashed", "dashDot": "dashed", "mediumDashDot": "dashed",
              "dashDotDot": "dotted", "mediumDashDotDot": "dashed", "slantDashDot": "dashed"}.get(style, style)
    if mapped not in ("thin", "medium", "thick", "dashed", "dotted", "double"):
        mapped = "thin"
    return BorderSide(mapped, _color(side.color) or "#000000")


def _style_from(cell, cache: dict) -> CellStyle:
    key = cell.style_id if hasattr(cell, "style_id") else None
    if key is not None and key in cache:
        return cache[key]
    f, fill, al, b = cell.font, cell.fill, cell.alignment, cell.border
    fill_color = None
    if fill is not None and getattr(fill, "fill_type", None) == "solid":
        fill_color = _color(fill.fgColor) or _color(fill.start_color)
    h = (al.horizontal or "general") if al else "general"
    h = {"centerContinuous": "center", "justify": "left", "fill": "left", "distributed": "center"}.get(h, h)
    v = (al.vertical or "bottom") if al else "bottom"
    v = {"justify": "center", "distributed": "center"}.get(v, v)
    style = CellStyle(
        font_family=f.name if f and f.name else None,
        font_size=float(f.sz) if f and f.sz else None,
        bold=bool(f and f.b), italic=bool(f and f.i),
        underline=bool(f and f.u and f.u != "none"), strike=bool(f and f.strike),
        color=_color(f.color) if f else None,
        fill=fill_color,
        h_align=h if h in ("general", "left", "center", "right") else "general",
        v_align=v if v in ("top", "center", "bottom") else "bottom",
        wrap=bool(al and al.wrap_text), indent=int(al.indent or 0) if al else 0,
        number_format=cell.number_format or "General",
        border_top=_border(b.top) if b else None, border_bottom=_border(b.bottom) if b else None,
        border_left=_border(b.left) if b else None, border_right=_border(b.right) if b else None,
    )
    style = intern_style(style)
    if key is not None:
        cache[key] = style
    return style


def _convert_value(v: Any, data_type: str) -> Any:
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, _dt.datetime):
        return date_to_serial(v)
    if isinstance(v, _dt.date):
        return date_to_serial(v)
    if isinstance(v, _dt.time):
        return (v.hour * 3600 + v.minute * 60 + v.second + v.microsecond / 1e6) / 86400
    if isinstance(v, _dt.timedelta):
        return v.total_seconds() / 86400
    if isinstance(v, str):
        if data_type == "e" and v in ALL_ERRORS:
            return ALL_ERRORS[v]
        return v
    return str(v)


def read_xlsx(path: Path) -> tuple[Workbook, list[str]]:
    """Load an .xlsx/.xlsm file. Returns the workbook and a list of user-facing warnings."""
    warnings: list[str] = []
    src = openpyxl.load_workbook(path, data_only=False, keep_links=False)
    try:
        cached_src = openpyxl.load_workbook(path, data_only=True, read_only=True, keep_links=False)
    except Exception as exc:  # cached values are a nice-to-have
        log.warning("Could not read cached values from %s: %s", path, exc)
        cached_src = None

    wb = Workbook([])
    try:
        df = src._fonts[0]
        wb.default_font_family = df.name or wb.default_font_family
        wb.default_font_size = float(df.sz or wb.default_font_size)
    except (AttributeError, IndexError, TypeError):
        pass

    style_cache: dict = {}
    skipped_charts = 0
    for ws in src.worksheets:
        sheet = Sheet(ws.title[:31])
        cached_ws = None
        if cached_src is not None and ws.title in cached_src.sheetnames:
            cached_ws = cached_src[ws.title]
        cached_values: dict[tuple[int, int], Any] = {}
        if cached_ws is not None:
            for row in cached_ws.iter_rows():
                for c in row:
                    if getattr(c, "value", None) is not None:
                        cached_values[(c.row - 1, c.column - 1)] = _convert_value(c.value, c.data_type)

        for row in ws.iter_rows():
            for c in row:
                if isinstance(c, MergedCell):
                    continue
                v = c.value
                has_style = c.has_style
                if v is None and not has_style and c.comment is None:
                    continue
                style = _style_from(c, style_cache) if has_style else DEFAULT_STYLE
                r0, c0 = c.row - 1, c.column - 1
                cell = Cell(style=style)
                if isinstance(v, ArrayFormula):
                    cell.formula = v.text if v.text.startswith("=") else "=" + v.text
                    cell.cached = cached_values.get((r0, c0))
                elif c.data_type == "f" and isinstance(v, str):
                    cell.formula = v
                    cell.cached = cached_values.get((r0, c0))
                else:
                    cell.value = _convert_value(v, c.data_type)
                if c.comment is not None:
                    cell.note = c.comment.text
                sheet.put(r0, c0, cell)

        for letter, dim in ws.column_dimensions.items():
            try:
                lo = (dim.min or openpyxl.utils.column_index_from_string(letter)) - 1
                hi = (dim.max or lo + 1) - 1
            except ValueError:
                continue
            for col in range(lo, min(hi, lo + 16384) + 1):
                if dim.width and dim.customWidth is not False:
                    px = _px_from_chars(dim.width)
                    if px != DEFAULT_COL_WIDTH:
                        sheet.col_widths[col] = px
                if dim.hidden:
                    sheet.hidden_cols.add(col)
        for idx, dim in ws.row_dimensions.items():
            if dim.height is not None:
                px = _px_from_points(dim.height)
                if px != DEFAULT_ROW_HEIGHT:
                    sheet.row_heights[idx - 1] = px
            if dim.hidden:
                sheet.hidden_rows.add(idx - 1)

        sheet.merged = [CellRange(m.min_row - 1, m.min_col - 1, m.max_row - 1, m.max_col - 1)
                        for m in ws.merged_cells.ranges]
        try:
            sheet.show_gridlines = bool(ws.sheet_view.showGridLines if ws.sheet_view.showGridLines is not None else True)
        except AttributeError:
            pass
        try:
            sheet.tab_color = _color(ws.sheet_properties.tabColor)
        except AttributeError:
            pass
        if ws.auto_filter is not None and ws.auto_filter.ref:
            from tabrix.engine.address import parse_range
            try:
                sheet.autofilter = parse_range(ws.auto_filter.ref)
            except ValueError:
                pass
        for ox in getattr(ws, "_charts", []):
            try:
                ch = read_chart(ox, sheet, sheet.col_width, sheet.row_height)
            except Exception as exc:  # unusual chart XML must never block opening the file
                log.info("Chart not imported: %s", exc)
                ch = None
            if ch is None:
                skipped_charts += 1
            else:
                sheet.charts.append(ch)
        wb.sheets.append(sheet)

    if cached_src is not None:
        try:
            cached_src.close()
        except Exception:
            pass
    if not wb.sheets:
        wb.sheets.append(Sheet("Sheet1"))
    if any(s.merged for s in wb.sheets):
        warnings.append("Merged cells are preserved when saving but are displayed unmerged in this version.")
    if skipped_charts:
        warnings.append(f"{skipped_charts} chart(s) in this file use features TABRIX does not support yet "
                        "(such as data on other sheets or combination charts) and will not be kept on save.")
    if path.suffix.lower() == ".xlsm":
        warnings.append("Macros (VBA) are not supported. Saving will create a macro-free .xlsx file.")
    if src.defined_names:
        try:
            n = len(src.defined_names)
        except TypeError:
            n = 0
        if n:
            warnings.append("Named ranges are not supported yet; formulas that use them will show #NAME? "
                            "unless a saved value is available.")
    wb.rebuild()
    return wb, warnings


# --------------------------------------------------------------------------- writing

def _ox_color(hex_color: Optional[str]) -> Optional[str]:
    if not hex_color:
        return None
    return "FF" + hex_color.lstrip("#").upper()[-6:]


class _StyleWriter:
    def __init__(self, wb: Workbook):
        self.wb = wb
        self.cache: dict[CellStyle, tuple] = {}

    def objects(self, st: CellStyle) -> tuple:
        got = self.cache.get(st)
        if got is not None:
            return got
        font = Font(name=st.font_family or self.wb.default_font_family,
                    sz=st.font_size or self.wb.default_font_size,
                    b=st.bold, i=st.italic, u="single" if st.underline else None, strike=st.strike,
                    color=_ox_color(st.color))
        fill = PatternFill(fill_type="solid", fgColor=_ox_color(st.fill), bgColor=_ox_color(st.fill)) if st.fill \
            else PatternFill(fill_type=None)
        align = Alignment(horizontal=None if st.h_align == "general" else st.h_align,
                          vertical=None if st.v_align == "bottom" else st.v_align,
                          wrap_text=st.wrap or None, indent=st.indent or 0)

        def side(bs: Optional[BorderSide]) -> Side:
            return Side(style=bs.style, color=_ox_color(bs.color)) if bs else Side()
        border = Border(top=side(st.border_top), bottom=side(st.border_bottom), left=side(st.border_left),
                        right=side(st.border_right))
        got = (font, fill, align, border, st.number_format or "General")
        self.cache[st] = got
        return got


def write_xlsx(wb: Workbook, path: Path) -> list[str]:
    """Save the workbook as .xlsx. Returns user-facing warnings."""
    warnings: list[str] = []
    out = openpyxl.Workbook()
    out.remove(out.active)
    sw = _StyleWriter(wb)
    for sheet in wb.sheets:
        ws = out.create_sheet(sheet.name)
        for (r, c), cell in sorted(sheet.cells.items()):
            target = ws.cell(row=r + 1, column=c + 1)
            if cell.formula is not None:
                target.value = cell.formula
            else:
                v = cell.value
                if isinstance(v, ErrorValue):
                    target.value = v.code
                    target.data_type = "e"
                elif isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
                    target.value = int(v)
                else:
                    target.value = v
                    if isinstance(v, str) and v.startswith("="):
                        target.data_type = "s"  # literal text that looks like a formula
            if cell.style is not DEFAULT_STYLE:
                font, fill, align, border, numfmt = sw.objects(cell.style)
                target.font, target.fill, target.alignment, target.border = font, fill, align, border
                target.number_format = numfmt
            elif wb.default_font_family != "Calibri" or wb.default_font_size != 11:
                target.font = sw.objects(DEFAULT_STYLE)[0]
            if cell.note:
                target.comment = Comment(cell.note, APP_NAME)
        for c, px in sheet.col_widths.items():
            ws.column_dimensions[get_column_letter(c + 1)].width = _chars_from_px(px)
        for c in sheet.hidden_cols:
            ws.column_dimensions[get_column_letter(c + 1)].hidden = True
        for r, px in sheet.row_heights.items():
            ws.row_dimensions[r + 1].height = _points_from_px(px)
        for r in sheet.hidden_rows:
            ws.row_dimensions[r + 1].hidden = True
        for m in sheet.merged:
            ws.merge_cells(start_row=m.r1 + 1, start_column=m.c1 + 1, end_row=m.r2 + 1, end_column=m.c2 + 1)
        ws.sheet_view.showGridLines = sheet.show_gridlines
        if sheet.tab_color:
            ws.sheet_properties.tabColor = _ox_color(sheet.tab_color)
        if sheet.autofilter is not None:
            ws.auto_filter.ref = sheet.autofilter.to_a1()
        for chart in sheet.charts:
            try:
                write_chart(ws, sheet, chart)
            except Exception as exc:
                log.warning("Could not save chart: %s", exc)
                warnings.append(f"A chart on sheet '{sheet.name}' could not be saved: {exc}")
    tmp = path.with_name(path.name + ".tmp")
    out.save(tmp)
    tmp.replace(path)
    return warnings
