"""Charts <-> openpyxl chart objects (best effort, basic chart types only)."""
from __future__ import annotations

import logging
from typing import Optional

from openpyxl.chart import AreaChart, BarChart, LineChart, PieChart, Reference, ScatterChart
from openpyxl.chart import Series as OxSeries

from tabrix.engine.address import CellRange, cell_name, parse_range
from tabrix.engine.chart import CHART_TYPES, Chart, chart_layout
from tabrix.engine.sheet import Sheet

log = logging.getLogger(__name__)

PX_PER_CM = 96 / 2.54


# --------------------------------------------------------------------------- writing

def _new_chart(kind: str):
    if kind in ("column", "bar"):
        ch = BarChart()
        ch.type = "col" if kind == "column" else "bar"
        ch.grouping = "clustered"
        return ch
    return {"line": LineChart, "area": AreaChart, "pie": PieChart, "scatter": ScatterChart}[kind]()


def write_chart(ws, sheet: Sheet, chart: Chart) -> None:
    rng = chart.source
    header, label = chart_layout(sheet, chart)
    ox = _new_chart(chart.kind)
    if chart.title:
        ox.title = chart.title
    if not chart.show_legend:
        ox.legend = None
    ox.width = chart.width / PX_PER_CM
    ox.height = chart.height / PX_PER_CM
    rows = chart.series_in_rows
    # In series-major orientation: index 0 of the "row" axis is the header, index 0 of the "col" axis the labels.
    if not rows:
        first_data_row = rng.r1 + (1 if header else 0)
        first_series_col = rng.c1 + (1 if label or chart.kind == "scatter" else 0)
    else:
        first_data_row = rng.c1 + (1 if header else 0)
        first_series_col = rng.r1 + (1 if label or chart.kind == "scatter" else 0)

    def ref(r1, c1, r2, c2):
        return Reference(ws, min_row=r1 + 1, min_col=c1 + 1, max_row=r2 + 1, max_col=c2 + 1)

    if chart.kind == "scatter":
        if not rows:
            xref = ref(first_data_row, rng.c1, rng.r2, rng.c1)
            for c in range(first_series_col, rng.c2 + 1):
                s = OxSeries(ref(rng.r1 if header else first_data_row, c, rng.r2, c), xref, title_from_data=header)
                s.marker.symbol = "circle"
                s.graphicalProperties.line.noFill = True
                ox.series.append(s)
        else:
            xref = ref(rng.r1, first_data_row, rng.r1, rng.c2)
            for r in range(first_series_col, rng.r2 + 1):
                s = OxSeries(ref(r, rng.c1 if header else first_data_row, r, rng.c2), xref, title_from_data=header)
                s.marker.symbol = "circle"
                s.graphicalProperties.line.noFill = True
                ox.series.append(s)
    else:
        if not rows:
            data = ref(rng.r1 if header else first_data_row, first_series_col, rng.r2, rng.c2)
            ox.add_data(data, titles_from_data=header)
            if label:
                ox.set_categories(ref(first_data_row, rng.c1, rng.r2, rng.c1))
        else:
            data = ref(first_series_col, rng.c1 if header else first_data_row, rng.r2, rng.c2)
            ox.add_data(data, titles_from_data=header, from_rows=True)
            if label:
                ox.set_categories(ref(rng.r1, first_data_row, rng.r1, rng.c2))
    ws.add_chart(ox, cell_name(*chart.anchor))


# --------------------------------------------------------------------------- reading

def _ref_range(formula: Optional[str], sheet_name: str) -> Optional[CellRange]:
    if not formula:
        return None
    sname, _, body = formula.rpartition("!")
    if sname and sname.strip("'").replace("''", "'") != sheet_name:
        raise ValueError("chart data on another sheet")
    return parse_range(body.replace("$", ""))


def _union(ranges: list[CellRange]) -> CellRange:
    return CellRange(min(r.r1 for r in ranges), min(r.c1 for r in ranges),
                     max(r.r2 for r in ranges), max(r.c2 for r in ranges))


def _title_text(title) -> str:
    try:
        parts = []
        for p in title.tx.rich.p:
            for run in (p.r or []):
                parts.append(run.t or "")
        return "".join(parts)
    except AttributeError:
        return ""


def _kind(ox) -> Optional[str]:
    tag = getattr(ox, "tagname", "")
    if tag in ("barChart", "bar3DChart"):
        return "bar" if getattr(ox, "barDir", "col") == "bar" else "column"
    return {"lineChart": "line", "line3DChart": "line", "areaChart": "area", "area3DChart": "area",
            "pieChart": "pie", "pie3DChart": "pie", "doughnutChart": "pie", "scatterChart": "scatter"}.get(tag)


def _f(ds) -> Optional[str]:
    if ds is None:
        return None
    for attr in ("numRef", "strRef"):
        r = getattr(ds, attr, None)
        if r is not None and r.f:
            return r.f
    return None


def read_chart(ox, sheet: Sheet, col_px, row_px) -> Optional[Chart]:
    """Convert an openpyxl chart read from a file. Returns None if it can't be represented."""
    kind = _kind(ox)
    if kind is None or kind not in CHART_TYPES or not ox.series:
        return None
    ranges, vals = [], []
    for s in ox.series:
        v = _ref_range(_f(s.val if kind != "scatter" else s.yVal), sheet.name)
        if v is None:
            return None
        vals.append(v)
        ranges.append(v)
        for extra in (s.cat if kind != "scatter" else s.xVal, ):
            e = _ref_range(_f(extra), sheet.name)
            if e is not None:
                ranges.append(e)
        tx = getattr(s, "tx", None)
        if tx is not None and tx.strRef is not None:
            t = _ref_range(tx.strRef.f, sheet.name)
            if t is not None:
                ranges.append(t)
    series_in_rows = all(v.rows == 1 for v in vals) and any(v.cols > 1 for v in vals)
    source = _union(ranges)
    anchor = (0, 0)
    width, height = 480, 288
    try:
        frm = ox.anchor._from
        anchor = (frm.row, frm.col)
        to = getattr(ox.anchor, "to", None)
        if to is not None:
            width = max(60, sum(col_px(c) for c in range(frm.col, to.col)))
            height = max(40, sum(row_px(r) for r in range(frm.row, to.row)))
        else:
            ext = getattr(ox.anchor, "ext", None)
            if ext is not None:
                width, height = int(ext.width / 9525), int(ext.height / 9525)
    except AttributeError:
        pass
    legend = getattr(ox, "legend", None) is not None
    return Chart(kind, source, _title_text(ox.title) if ox.title else "", anchor, width, height, legend,
                 series_in_rows)
