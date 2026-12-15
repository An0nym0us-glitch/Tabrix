"""Chart rendering (QPainter) and the floating chart objects shown over the grid."""
from __future__ import annotations

import math
from typing import TYPE_CHECKING, Callable, Optional

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QKeyEvent, QMouseEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QInputDialog, QMenu, QMessageBox, QWidget

from tabrix import APP_NAME
from tabrix.engine.address import parse_range
from tabrix.engine.chart import CHART_TYPES, Chart, ChartData, chart_data
from tabrix.engine.formula.values import format_general_number

from .theme import Theme

if TYPE_CHECKING:
    from .grid.grid_widget import GridWidget

SERIES_COLORS = ["#0E8A6E", "#4472C4", "#ED7D31", "#A5A5A5", "#FFC000", "#5B9BD5", "#70AD47", "#7030A0",
                 "#C00000", "#2F5496"]


def series_color(i: int) -> QColor:
    return QColor(SERIES_COLORS[i % len(SERIES_COLORS)])


def nice_ticks(lo: float, hi: float, target: int = 5) -> list[float]:
    """Round axis tick values covering [lo, hi] (0 is always included for bar-like charts by the caller)."""
    if not (math.isfinite(lo) and math.isfinite(hi)):
        return [0.0, 1.0]
    if hi == lo:
        hi, lo = (hi + 1, lo - 1) if hi != 0 else (1.0, 0.0)
    raw = (hi - lo) / max(1, target)
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    start = math.floor(lo / step) * step
    ticks = []
    v = start
    while v < hi + step * 0.5 and len(ticks) < 50:
        ticks.append(round(v, 10))
        v += step
    if ticks[-1] < hi:
        ticks.append(round(ticks[-1] + step, 10))
    return ticks


def _fmt(v: float) -> str:
    if abs(v) >= 1e6 and v == int(v):
        return f"{v / 1e6:g}M"
    if abs(v) >= 1e4 and v == int(v):
        return f"{v:,.0f}"
    return format_general_number(v)


def paint_chart(p: QPainter, rect: QRect, chart: Chart, data: ChartData, theme: Theme, scale: float = 1.0) -> None:
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    bg, fg, muted, grid_col = QColor(theme.grid_bg), QColor(theme.text), QColor(theme.text_muted), \
        QColor(theme.grid_line)
    p.fillRect(rect, bg)
    p.setPen(QPen(QColor(theme.border), 1))
    p.drawRect(rect.adjusted(0, 0, -1, -1))
    pad = int(10 * scale)
    area = rect.adjusted(pad, pad, -pad, -pad)
    base_font = QFont(p.font())
    base_font.setPixelSize(max(7, int(11 * scale)))

    title = chart.title or (data.series[0].name if len(data.series) == 1 and data.series[0].name else "")
    if title:
        tf = QFont(base_font)
        tf.setPixelSize(max(8, int(15 * scale)))
        tf.setBold(True)
        p.setFont(tf)
        p.setPen(fg)
        th = QFontMetrics(tf).height()
        p.drawText(QRect(area.left(), area.top(), area.width(), th), Qt.AlignCenter, title)
        area.setTop(area.top() + th + int(6 * scale))
    p.setFont(base_font)
    fm = QFontMetrics(base_font)

    if data.empty:
        p.setPen(muted)
        p.drawText(area, Qt.AlignCenter | Qt.TextWordWrap,
                   f"No numbers to chart in {chart.source.to_a1()}.\nSelect data that includes numeric values.")
        p.restore()
        return

    # legend
    names = data.categories if chart.kind == "pie" else [s.name for s in data.series]
    if chart.show_legend and names:
        lh = fm.height() + int(4 * scale)
        y = area.bottom() - lh
        x = area.left()
        sw = int(9 * scale)
        items = []
        total = 0
        for i, n in enumerate(names[:20]):
            w = sw + 4 + fm.horizontalAdvance(n) + int(14 * scale)
            items.append((i, n, w))
            total += w
        x = area.left() + max(0, (area.width() - total) // 2)
        for i, n, w in items:
            if x + w > area.right() + 4:
                break
            p.fillRect(QRect(x, y + (lh - sw) // 2, sw, sw), series_color(i))
            p.setPen(fg)
            p.drawText(QRect(x + sw + 4, y, w, lh), Qt.AlignVCenter | Qt.AlignLeft, n)
            x += w
        area.setBottom(y - int(4 * scale))

    if chart.kind == "pie":
        _paint_pie(p, area, data, fg, bg, fm)
    else:
        _paint_axes_chart(p, area, chart, data, fg, muted, grid_col, fm, scale)
    p.restore()


def _paint_pie(p: QPainter, area: QRect, data: ChartData, fg: QColor, bg: QColor, fm: QFontMetrics) -> None:
    vals = [max(0.0, v or 0.0) for v in data.series[0].values]
    total = sum(vals)
    side = min(area.width(), area.height()) - 8
    if total <= 0 or side < 20:
        p.setPen(fg)
        p.drawText(area, Qt.AlignCenter, "No positive values to chart.")
        return
    box = QRectF(area.center().x() - side / 2, area.center().y() - side / 2, side, side)
    angle = 90.0
    p.setPen(QPen(bg, 1.5))
    mids = []
    for i, v in enumerate(vals):
        span = 360.0 * v / total
        p.setBrush(series_color(i))
        p.drawPie(box, int(angle * 16), int(-span * 16))
        mids.append((angle - span / 2, v))
        angle -= span
    p.setPen(QColor("#FFFFFF"))
    r = side * 0.32
    for mid, v in mids:
        if v / total < 0.05:
            continue
        a = math.radians(mid)
        pt = QPointF(box.center().x() + r * math.cos(a), box.center().y() - r * math.sin(a))
        label = f"{v / total:.0%}"
        w = fm.horizontalAdvance(label)
        p.drawText(QRectF(pt.x() - w / 2 - 2, pt.y() - fm.height() / 2, w + 4, fm.height()), Qt.AlignCenter, label)


def _paint_axes_chart(p, area: QRect, chart: Chart, data: ChartData, fg, muted, grid_col, fm, scale) -> None:
    horizontal = chart.kind == "bar"
    values = [v for s in data.series for v in s.values if v is not None]
    lo, hi = min(values), max(values)
    if chart.kind in ("column", "bar", "area"):
        lo, hi = min(lo, 0.0), max(hi, 0.0)
    ticks = nice_ticks(lo, hi)
    vmin, vmax = ticks[0], ticks[-1]
    labels = [_fmt(t) for t in ticks]
    n = len(data.categories)
    scatter = chart.kind == "scatter" and data.x_values is not None
    xs = [x for x in (data.x_values or []) if x is not None]
    xticks = nice_ticks(min(xs), max(xs)) if scatter and xs else []

    if horizontal:
        label_w = min(area.width() // 3, max((fm.horizontalAdvance(c) for c in data.categories), default=0) + 6)
        plot = area.adjusted(label_w, 0, -4, -fm.height() - 4)
    else:
        label_w = max(fm.horizontalAdvance(t) for t in labels) + 6
        plot = area.adjusted(label_w, 2, -4, -fm.height() - 6)
    if plot.width() < 20 or plot.height() < 20:
        return

    def vpos(v: float) -> float:
        f = (v - vmin) / (vmax - vmin) if vmax != vmin else 0
        return plot.left() + f * plot.width() if horizontal else plot.bottom() - f * plot.height()

    # value gridlines + labels
    for t, lab in zip(ticks, labels):
        pos = vpos(t)
        p.setPen(QPen(grid_col, 1))
        if horizontal:
            p.drawLine(QPointF(pos, plot.top()), QPointF(pos, plot.bottom()))
            p.setPen(muted)
            w = fm.horizontalAdvance(lab)
            p.drawText(QRectF(pos - w / 2 - 2, plot.bottom() + 3, w + 4, fm.height()), Qt.AlignCenter, lab)
        else:
            p.drawLine(QPointF(plot.left(), pos), QPointF(plot.right(), pos))
            p.setPen(muted)
            p.drawText(QRectF(area.left(), pos - fm.height() / 2, label_w - 6, fm.height()),
                       Qt.AlignRight | Qt.AlignVCenter, lab)

    if scatter:
        x0, x1 = xticks[0], xticks[-1]

        def xpos(x: float) -> float:
            return plot.left() + (x - x0) / ((x1 - x0) or 1) * plot.width()
        for t in xticks:
            lab = _fmt(t)
            w = fm.horizontalAdvance(lab)
            p.setPen(muted)
            p.drawText(QRectF(xpos(t) - w / 2 - 2, plot.bottom() + 3, w + 4, fm.height()), Qt.AlignCenter, lab)
        rad = max(2.0, 3.5 * scale)
        for si, s in enumerate(data.series):
            p.setPen(Qt.NoPen)
            p.setBrush(series_color(si))
            for x, y in zip(data.x_values or [], s.values):
                if x is not None and y is not None:
                    p.drawEllipse(QPointF(xpos(x), vpos(y)), rad, rad)
        return

    # category axis
    if n == 0:
        return
    band = (plot.height() if horizontal else plot.width()) / n
    p.setPen(QPen(muted, 1))
    if horizontal:
        p.drawLine(plot.topLeft(), plot.bottomLeft())
    else:
        zero = vpos(max(vmin, min(0.0, vmax)))
        p.drawLine(QPointF(plot.left(), zero), QPointF(plot.right(), zero))
    step = 1
    if not horizontal:
        widest = max(fm.horizontalAdvance(c) for c in data.categories) + 6
        step = max(1, math.ceil(widest / max(1.0, band)))
    else:
        step = max(1, math.ceil(fm.height() / max(1.0, band)))
    for i, cat in enumerate(data.categories):
        if i % step:
            continue
        p.setPen(muted)
        if horizontal:
            y = plot.top() + band * i
            p.drawText(QRectF(area.left(), y, label_w - 6, band), Qt.AlignRight | Qt.AlignVCenter,
                       fm.elidedText(cat, Qt.ElideRight, label_w - 6))
        else:
            x = plot.left() + band * i
            p.drawText(QRectF(x - band * (step - 1) / 2, plot.bottom() + 3, band * step, fm.height()),
                       Qt.AlignCenter, fm.elidedText(cat, Qt.ElideRight, int(band * step)))

    k = len(data.series)
    if chart.kind in ("column", "bar"):
        group = band * 0.72
        bw = group / max(1, k)
        zero = vpos(max(vmin, min(0.0, vmax)))
        for si, s in enumerate(data.series):
            p.setPen(Qt.NoPen)
            p.setBrush(series_color(si))
            for i, v in enumerate(s.values):
                if v is None:
                    continue
                off = band * i + (band - group) / 2 + bw * si
                pos = vpos(v)
                if horizontal:
                    p.drawRect(QRectF(min(zero, pos), plot.top() + off, abs(pos - zero), bw * 0.92))
                else:
                    p.drawRect(QRectF(plot.left() + off, min(zero, pos), bw * 0.92, abs(pos - zero)))
        return

    centers = [plot.left() + band * (i + 0.5) for i in range(n)]
    for si, s in enumerate(data.series):
        col = series_color(si)
        pts = [(QPointF(centers[i], vpos(v)) if v is not None else None) for i, v in enumerate(s.values)]
        if chart.kind == "area":
            fill = QColor(col)
            fill.setAlpha(110)
            path = QPainterPath()
            base = vpos(max(vmin, min(0.0, vmax)))
            run: list[QPointF] = []
            for pt in pts + [None]:
                if pt is not None:
                    run.append(pt)
                elif run:
                    path.moveTo(run[0].x(), base)
                    for q in run:
                        path.lineTo(q)
                    path.lineTo(run[-1].x(), base)
                    path.closeSubpath()
                    run = []
            p.setPen(QPen(col, max(1.0, 1.5 * scale)))
            p.setBrush(QBrush(fill))
            p.drawPath(path)
            continue
        p.setPen(QPen(col, max(1.0, 2.2 * scale), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        prev = None
        for pt in pts:
            if pt is not None and prev is not None:
                p.drawLine(prev, pt)
            prev = pt
        p.setBrush(col)
        rad = max(2.0, 3.0 * scale)
        for pt in pts:
            if pt is not None:
                p.drawEllipse(pt, rad, rad)


# --------------------------------------------------------------------------- floating chart objects

class ChartItem(QWidget):
    HANDLE = 9

    def __init__(self, layer: "ChartLayer", chart: Chart):
        super().__init__(layer.grid.viewport())
        self.layer, self.chart = layer, chart
        self.setFocusPolicy(Qt.ClickFocus)
        self.setMouseTracking(True)
        self.setCursor(Qt.SizeAllCursor)
        self._drag: Optional[str] = None
        self._press = QPoint()
        self._orig = QRect()
        self.setToolTip(f"{CHART_TYPES.get(chart.kind, chart.kind)} chart of {chart.source.to_a1()}")

    @property
    def grid(self) -> "GridWidget":
        return self.layer.grid

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        data = chart_data(self.grid.sheet, self.chart)
        paint_chart(p, self.rect(), self.chart, data, self.grid.theme, self.grid.zoom)
        if self.hasFocus():
            p.setPen(QPen(QColor(self.grid.theme.selection_border), 2))
            p.setBrush(Qt.NoBrush)
            p.drawRect(self.rect().adjusted(1, 1, -1, -1))
            h = self.HANDLE
            p.fillRect(QRect(self.width() - h, self.height() - h, h, h), QColor(self.grid.theme.selection_border))
        p.end()

    def focusInEvent(self, e) -> None:
        self.raise_()
        self.update()
        super().focusInEvent(e)

    def focusOutEvent(self, e) -> None:
        self.update()
        super().focusOutEvent(e)

    def _in_handle(self, pos: QPoint) -> bool:
        return pos.x() >= self.width() - self.HANDLE - 3 and pos.y() >= self.height() - self.HANDLE - 3

    def mousePressEvent(self, e: QMouseEvent) -> None:
        self.setFocus()
        if e.button() == Qt.RightButton:
            self.layer.context_menu(self, e.globalPosition().toPoint())
            return
        if e.button() != Qt.LeftButton:
            return
        self._press = e.globalPosition().toPoint()
        self._orig = self.geometry()
        self._drag = "resize" if self._in_handle(e.position().toPoint()) else "move"

    def mouseMoveEvent(self, e: QMouseEvent) -> None:
        if not self._drag:
            self.setCursor(Qt.SizeFDiagCursor if self._in_handle(e.position().toPoint()) else Qt.SizeAllCursor)
            return
        d = e.globalPosition().toPoint() - self._press
        if self._drag == "move":
            self.move(self._orig.topLeft() + d)
        else:
            self.resize(max(80, self._orig.width() + d.x()), max(60, self._orig.height() + d.y()))

    def mouseReleaseEvent(self, e: QMouseEvent) -> None:
        drag, self._drag = self._drag, None
        if drag == "move" and self.geometry().topLeft() != self._orig.topLeft():
            g = self.grid
            pt = QPoint(max(self.x(), g.header_w), max(self.y(), g.header_h))
            r, c = g.cell_at(pt)
            self.layer.update_chart(self.chart, "Move Chart", anchor=(r, c))
        elif drag == "resize" and self.size() != self._orig.size():
            z = self.grid.zoom
            self.layer.update_chart(self.chart, "Resize Chart", width=int(self.width() / z),
                                    height=int(self.height() / z))

    def mouseDoubleClickEvent(self, e: QMouseEvent) -> None:
        self.layer.edit_title(self)

    def keyPressEvent(self, e: QKeyEvent) -> None:
        if e.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self.layer.remove(self.chart)
        elif e.key() == Qt.Key_Escape:
            self.grid.setFocus()
        else:
            super().keyPressEvent(e)


class ChartLayer:
    """Keeps one ChartItem per chart of the grid's current sheet, positioned over the cells."""

    def __init__(self, grid: "GridWidget", doc_fn: Callable, on_change: Callable[[], None]):
        self.grid = grid
        self.doc_fn = doc_fn
        self.on_change = on_change
        self.items: dict[int, ChartItem] = {}

    def sync(self) -> None:
        g = self.grid
        charts = {ch.id: ch for ch in g.sheet.charts}
        for cid in list(self.items):
            if cid not in charts:
                self.items.pop(cid).deleteLater()
        for cid, ch in charts.items():
            item = self.items.get(cid)
            if item is None:
                item = ChartItem(self, ch)
                self.items[cid] = item
            item.chart = ch
            self._place(item)
            item.update()

    def _place(self, item: ChartItem) -> None:
        g = self.grid
        r, c = item.chart.anchor
        # anchors far outside the viewport are simply hidden (avoids summing huge row ranges)
        if r < g.top_row - 400 or c < g.left_col - 200 or r > g.last_visible_row() + 2 or \
                c > g.left_col + 400:
            item.hide()
            return
        rect = g.cell_rect(r, c)
        w, h = int(item.chart.width * g.zoom), int(item.chart.height * g.zoom)
        geo = QRect(rect.x(), rect.y(), w, h)
        if item._drag:
            return  # the user is moving/resizing it
        vis = QRect(0, 0, g.viewport().width(), g.viewport().height())
        item.setGeometry(geo)
        item.setVisible(geo.intersects(vis))

    def selected(self) -> Optional[Chart]:
        for item in self.items.values():
            if item.hasFocus():
                return item.chart
        return None

    def focus_chart(self, chart_id: int) -> None:
        item = self.items.get(chart_id)
        if item is not None:
            item.show()
            item.setFocus()

    # ------------------------------------------------------------------ edits
    def update_chart(self, chart: Chart, label: str, **changes) -> None:
        doc = self.doc_fn()
        doc.update_chart(self.grid.sheet, chart.id, label, **changes)
        self.sync()
        self.on_change()

    def remove(self, chart: Chart) -> None:
        self.doc_fn().remove_chart(self.grid.sheet, chart.id)
        self.grid.setFocus()
        self.sync()
        self.on_change()

    def edit_title(self, item: ChartItem) -> None:
        text, ok = QInputDialog.getText(self.grid, "Chart Title", "Title:", text=item.chart.title)
        if ok:
            self.update_chart(item.chart, "Chart Title", title=text.strip())

    def edit_source(self, item: ChartItem) -> None:
        text, ok = QInputDialog.getText(self.grid, "Select Data", "Chart data range (e.g. A1:D5):",
                                        text=item.chart.source.to_a1())
        if not ok:
            return
        try:
            rng = parse_range(text.strip().split("!")[-1])
        except ValueError:
            QMessageBox.warning(self.grid, APP_NAME, f"'{text}' is not a valid range.")
            return
        if rng.area > 100_000:
            QMessageBox.warning(self.grid, APP_NAME, "That range is too large to chart.")
            return
        self.update_chart(item.chart, "Chart Data", source=rng)

    def context_menu(self, item: ChartItem, pos: QPoint) -> None:
        ch = item.chart
        m = QMenu(self.grid)
        types = m.addMenu("Change Chart Type")
        for kind, label in CHART_TYPES.items():
            a = types.addAction(label, lambda k=kind: self.update_chart(item.chart, "Change Chart Type", kind=k))
            a.setCheckable(True)
            a.setChecked(kind == ch.kind)
        m.addAction("Edit Title…", lambda: self.edit_title(item))
        m.addAction("Select Data…", lambda: self.edit_source(item))
        m.addAction("Switch Row/Column",
                    lambda: self.update_chart(item.chart, "Switch Row/Column", series_in_rows=not ch.series_in_rows))
        leg = m.addAction("Show Legend",
                          lambda: self.update_chart(item.chart, "Legend", show_legend=not item.chart.show_legend))
        leg.setCheckable(True)
        leg.setChecked(ch.show_legend)
        m.addSeparator()
        m.addAction("Delete Chart", lambda: self.remove(item.chart))
        m.exec(pos)
