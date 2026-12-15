"""The spreadsheet grid: a custom-painted, virtualised view over one Sheet.

Only visible cells are painted, so cost is independent of sheet size. All
edits go through :class:`tabrix.engine.document.Document`, which records undo.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QKeyEvent, QMouseEvent, QPainter, QPainterPath, QPen,
                           QPolygon, QWheelEvent)
from PySide6.QtWidgets import QAbstractScrollArea, QLineEdit, QToolTip, QWidget

from tabrix.engine.address import MAX_COLS, MAX_ROWS, CellRange, cell_name, col_to_letters
from tabrix.engine.document import Document, FormulaSyntaxError
from tabrix.engine.numfmt import format_value
from tabrix.engine.sheet import Sheet
from tabrix.engine.style import CellStyle

from ..theme import LIGHT, Theme, qcolor
from .selection import Selection

log = logging.getLogger(__name__)

RESIZE_MARGIN = 4
FILL_HANDLE = 6
_POINT_MODE_CHARS = set("=(+-*/^,&<>:;")


@dataclass
class _Hit:
    area: str            # cell | colhdr | rowhdr | corner | colresize | rowresize | fill | filterbtn | none
    row: int = -1
    col: int = -1


class CellEditor(QLineEdit):
    """In-cell editor. Enter/Tab/Escape are reported to the grid."""

    def __init__(self, grid: "GridWidget"):
        super().__init__(grid.viewport())
        self.grid = grid
        self.setFrame(False)
        self.hide()

    def event(self, e) -> bool:
        # Tab must commit the edit, not move keyboard focus to another widget
        if e.type() == QEvent.KeyPress and e.key() in (Qt.Key_Tab, Qt.Key_Backtab):
            self.keyPressEvent(e)
            return True
        return super().event(e)

    def keyPressEvent(self, e: QKeyEvent) -> None:
        k, mods = e.key(), e.modifiers()
        if k in (Qt.Key_Return, Qt.Key_Enter):
            if mods & Qt.ControlModifier:
                self.grid.commit_edit(fill_selection=True)
            else:
                self.grid.commit_edit(move=(-1 if mods & Qt.ShiftModifier else 1, 0))
            return
        if k == Qt.Key_Tab:
            self.grid.commit_edit(move=(0, 1))
            return
        if k == Qt.Key_Backtab:
            self.grid.commit_edit(move=(0, -1))
            return
        if k == Qt.Key_Escape:
            self.grid.cancel_edit()
            return
        if k in (Qt.Key_Up, Qt.Key_Down) and not self.grid.edit_from_f2:
            self.grid.commit_edit(move=(-1 if k == Qt.Key_Up else 1, 0))
            return
        if k in (Qt.Key_Left, Qt.Key_Right) and not self.grid.edit_from_f2 and not self.text().startswith("="):
            self.grid.commit_edit(move=(0, -1 if k == Qt.Key_Left else 1))
            return
        super().keyPressEvent(e)



class GridWidget(QAbstractScrollArea):
    selectionChanged = Signal()
    editTextChanged = Signal(str)
    editingStateChanged = Signal(bool)
    editError = Signal(str)
    contextMenuRequested = Signal(QPoint, str)  # global position, area: cell | colhdr | rowhdr
    filterButtonClicked = Signal(int, QPoint)
    zoomChanged = Signal(int)
    selectionFinished = Signal()     # mouse selection completed (used by Format Painter)
    escapePressed = Signal()
    viewChanged = Signal()           # scrolled, zoomed, resized or refreshed (floating charts follow)

    def __init__(self, doc: Document, sheet: Sheet, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.doc = doc
        self.sheet = sheet
        self.theme: Theme = LIGHT
        self.sel = Selection()
        self.zoom = 1.0
        self.top_row = 0
        self.left_col = 0
        self.show_headings = True
        self.show_formulas = False
        self.enter_moves = "down"
        self.copy_marquee: Optional[CellRange] = None
        self._marquee_offset = 0
        self._marquee_timer = QTimer(self, interval=120, timeout=self._tick_marquee)
        self._drag: Optional[str] = None
        self._drag_origin: tuple[int, int] = (0, 0)
        self._resize_index = -1
        self._resize_start = 0
        self._resize_orig = 0
        self._fill_target: Optional[CellRange] = None
        self._autoscroll = QTimer(self, interval=40, timeout=self._on_autoscroll)
        self._last_mouse = QPoint()
        self._font_cache: dict[tuple, QFont] = {}
        self.editing: Optional[tuple[int, int]] = None
        self.edit_from_f2 = False
        self.editor = CellEditor(self)
        self.editor.textEdited.connect(self.editTextChanged.emit)
        self.setFocusPolicy(Qt.StrongFocus)
        self.viewport().setMouseTracking(True)
        self.viewport().setAttribute(Qt.WA_OpaquePaintEvent)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.verticalScrollBar().valueChanged.connect(self._on_vscroll)
        self.horizontalScrollBar().valueChanged.connect(self._on_hscroll)
        self.setFrameShape(QAbstractScrollArea.NoFrame)
        self.setAttribute(Qt.WA_InputMethodEnabled)
        self._update_scrollbars()

    # ------------------------------------------------------------------ configuration
    def set_theme(self, theme: Theme) -> None:
        self.theme = theme
        self.editor.setStyleSheet(f"QLineEdit {{ background: {theme.grid_bg}; color: {theme.text}; border: none; "
                                  f"padding: 0 2px; selection-background-color: {theme.accent}; }}")
        self.viewport().update()

    def set_sheet(self, sheet: Sheet, selection: Optional[Selection] = None,
                  scroll: tuple[int, int] = (0, 0)) -> None:
        if self.editing:
            self.commit_edit()
        self.sheet = sheet
        self.sel = selection or Selection()
        self.top_row, self.left_col = scroll
        self.copy_marquee = None
        self._update_scrollbars()
        self.viewport().update()
        self.viewChanged.emit()
        self.selectionChanged.emit()

    def set_zoom(self, percent: int) -> None:
        percent = max(10, min(400, int(percent)))
        self.zoom = percent / 100.0
        self._font_cache.clear()
        if self.editing:
            self._place_editor()
        self._update_scrollbars()
        self.viewport().update()
        self.zoomChanged.emit(percent)
        self.viewChanged.emit()

    def refresh(self) -> None:
        self._update_scrollbars()
        self.viewport().update()
        self.viewChanged.emit()

    # ------------------------------------------------------------------ geometry
    @property
    def header_h(self) -> int:
        return int(round(22 * self.zoom)) if self.show_headings else 0

    @property
    def header_w(self) -> int:
        if not self.show_headings:
            return 0
        digits = max(3, len(str(self.last_visible_row() + 1)))
        fm = QFontMetrics(self._header_font())
        return max(int(30 * self.zoom), fm.horizontalAdvance("9" * digits) + int(12 * self.zoom))

    def col_w(self, c: int) -> int:
        w = self.sheet.col_width(c)
        return int(round(w * self.zoom)) if w else 0

    def row_h(self, r: int) -> int:
        h = self.sheet.row_height(r)
        return int(round(h * self.zoom)) if h else 0

    def visible_cols(self) -> list[tuple[int, int, int]]:
        """[(col, x, width)] for columns intersecting the viewport."""
        out = []
        x = self.header_w
        vw = self.viewport().width()
        c = self.left_col
        while x < vw and c < MAX_COLS:
            w = self.col_w(c)
            if w:
                out.append((c, x, w))
            x += w
            c += 1
        return out

    def visible_rows(self) -> list[tuple[int, int, int]]:
        out = []
        y = self.header_h
        vh = self.viewport().height()
        r = self.top_row
        while y < vh and r < MAX_ROWS:
            h = self.row_h(r)
            if h:
                out.append((r, y, h))
            y += h
            r += 1
        return out

    def last_visible_row(self) -> int:
        h = max(1, self.viewport().height())
        rows = max(1, int(h / max(1, 20 * self.zoom)))
        return self.top_row + rows

    def col_x(self, c: int) -> Optional[int]:
        """x of column c's left edge, or None if left of the viewport origin."""
        if c < self.left_col:
            return None
        x = self.header_w
        for cc in range(self.left_col, c):
            x += self.col_w(cc)
            if x > self.viewport().width() + 4000:
                return x
        return x

    def row_y(self, r: int) -> Optional[int]:
        if r < self.top_row:
            return None
        y = self.header_h
        for rr in range(self.top_row, r):
            y += self.row_h(rr)
            if y > self.viewport().height() + 4000:
                return y
        return y

    def cell_rect(self, r: int, c: int) -> QRect:
        x = self.col_x(c)
        y = self.row_y(r)
        if x is None:
            x = self.header_w - sum(self.col_w(cc) for cc in range(c, self.left_col))
        if y is None:
            y = self.header_h - sum(self.row_h(rr) for rr in range(r, self.top_row))
        return QRect(x, y, self.col_w(c), self.row_h(r))

    def range_rect(self, rng: CellRange) -> QRect:
        """Viewport rectangle of a range, clipped to a sane extent for huge ranges."""
        vw, vh = self.viewport().width(), self.viewport().height()
        r1 = max(rng.r1, self.top_row - 1) if rng.r1 < self.top_row else rng.r1
        c1 = max(rng.c1, self.left_col - 1) if rng.c1 < self.left_col else rng.c1
        tl = self.cell_rect(r1, c1).topLeft()
        if rng.r1 < self.top_row - 1:
            tl.setY(-10)
        if rng.c1 < self.left_col - 1:
            tl.setX(-10)
        last_r = min(rng.r2, self.last_visible_row() + 2)
        x_end = self.col_x(rng.c2 + 1) if rng.c2 + 1 >= self.left_col else self.header_w - 1
        if x_end is None or rng.c2 >= MAX_COLS - 1 or x_end > vw + 4000:
            x_end = vw + 10 if (x_end is None or x_end > vw) else x_end
        y_end = self.row_y(last_r + 1) if last_r + 1 >= self.top_row else self.header_h - 1
        if rng.r2 > last_r or y_end is None:
            y_end = vh + 10
        return QRect(QPoint(tl.x(), tl.y()), QPoint(x_end - 1, y_end - 1))

    def hit_test(self, pos: QPoint) -> _Hit:
        x, y = pos.x(), pos.y()
        hw, hh = self.header_w, self.header_h
        if x < hw and y < hh:
            return _Hit("corner")
        if y < hh:
            for c, cx, w in self.visible_cols():
                if abs(x - (cx + w)) <= RESIZE_MARGIN:
                    return _Hit("colresize", col=c)
                if cx <= x < cx + w:
                    return _Hit("colhdr", col=c)
            return _Hit("none")
        if x < hw:
            for r, ry, h in self.visible_rows():
                if abs(y - (ry + h)) <= max(2, RESIZE_MARGIN - 1):
                    return _Hit("rowresize", row=r)
                if ry <= y < ry + h:
                    return _Hit("rowhdr", row=r)
            return _Hit("none")
        fr = self._fill_handle_rect()
        if fr is not None and fr.adjusted(-2, -2, 2, 2).contains(pos):
            return _Hit("fill")
        row = col = -1
        cy = cx = 0
        for r, ry, h in self.visible_rows():
            if ry <= y < ry + h:
                row, cy = r, ry
                break
        for c, cxx, w in self.visible_cols():
            if cxx <= x < cxx + w:
                col, cx = c, cxx
                break
        if row < 0 or col < 0:
            return _Hit("none")
        af = self.sheet.autofilter
        if af is not None and row == af.r1 and af.c1 <= col <= af.c2:
            btn = self._filter_button_rect(QRect(cx, cy, self.col_w(col), self.row_h(row)))
            if btn.contains(pos):
                return _Hit("filterbtn", row, col)
        return _Hit("cell", row, col)

    def cell_at(self, pos: QPoint, clamp: bool = True) -> tuple[int, int]:
        """Nearest cell for a viewport point (also beyond the edges, for drag-extend)."""
        x, y = pos.x(), pos.y()
        r = self.top_row
        yy = self.header_h
        if y < yy:
            r = max(0, self.top_row - 1)
        else:
            while r < MAX_ROWS - 1:
                h = self.row_h(r)
                if yy + h > y:
                    break
                yy += h
                r += 1
                if yy > self.viewport().height() + 200:
                    break
        c = self.left_col
        xx = self.header_w
        if x < xx:
            c = max(0, self.left_col - 1)
        else:
            while c < MAX_COLS - 1:
                w = self.col_w(c)
                if xx + w > x:
                    break
                xx += w
                c += 1
                if xx > self.viewport().width() + 200:
                    break
        return r, c

    # ------------------------------------------------------------------ scrolling
    def _used_extent(self) -> tuple[int, int]:
        mr, mc = self.sheet.used_bounds()
        return mr, mc

    def _update_scrollbars(self) -> None:
        mr, mc = self._used_extent()
        vis_r = max(1, int(self.viewport().height() / max(1, 20 * self.zoom)))
        vis_c = max(1, int(self.viewport().width() / max(1, 64 * self.zoom)))
        vmax = min(MAX_ROWS - 1, max(mr + vis_r, self.top_row + vis_r, self.sel.active[0]) + 50)
        hmax = min(MAX_COLS - 1, max(mc + vis_c, self.left_col + vis_c, self.sel.active[1]) + 10)
        vs, hs = self.verticalScrollBar(), self.horizontalScrollBar()
        vs.blockSignals(True)
        hs.blockSignals(True)
        vs.setRange(0, vmax)
        vs.setPageStep(vis_r)
        vs.setSingleStep(1)
        vs.setValue(self.top_row)
        hs.setRange(0, hmax)
        hs.setPageStep(vis_c)
        hs.setSingleStep(1)
        hs.setValue(self.left_col)
        vs.blockSignals(False)
        hs.blockSignals(False)
        self.viewChanged.emit()

    def _on_vscroll(self, v: int) -> None:
        self.top_row = max(0, min(v, MAX_ROWS - 1))
        if self.editing:
            self._place_editor()
        if v >= self.verticalScrollBar().maximum() - 2:
            self._update_scrollbars()
        self.viewport().update()
        self.viewChanged.emit()

    def _on_hscroll(self, v: int) -> None:
        self.left_col = max(0, min(v, MAX_COLS - 1))
        if self.editing:
            self._place_editor()
        if v >= self.horizontalScrollBar().maximum() - 2:
            self._update_scrollbars()
        self.viewport().update()
        self.viewChanged.emit()

    def scroll_to(self, r: int, c: int) -> None:
        """Scroll the minimum amount needed to make cell (r, c) fully visible."""
        rows = self.visible_rows()
        cols = self.visible_cols()
        vh, vw = self.viewport().height(), self.viewport().width()
        if r < self.top_row:
            self.top_row = r
        else:
            full_rows = [rr for rr, y, h in rows if y + h <= vh]
            if not full_rows or r > full_rows[-1]:
                # walk upwards from r until the viewport is filled
                y = vh - self.header_h
                top = r
                while top > 0 and y - self.row_h(top) >= 0:
                    y -= self.row_h(top)
                    top -= 1
                self.top_row = min(r, top + 1)
        if c < self.left_col:
            self.left_col = c
        else:
            full_cols = [cc for cc, x, w in cols if x + w <= vw]
            if not full_cols or c > full_cols[-1]:
                x = vw - self.header_w
                left = c
                while left > 0 and x - self.col_w(left) >= 0:
                    x -= self.col_w(left)
                    left -= 1
                self.left_col = min(c, left + 1)
        self._update_scrollbars()
        self.viewport().update()

    def _on_autoscroll(self) -> None:
        if not self._drag:
            self._autoscroll.stop()
            return
        pos = self._last_mouse
        vw, vh = self.viewport().width(), self.viewport().height()
        moved = False
        if pos.y() > vh and self._drag != "colsel":
            self.top_row = min(MAX_ROWS - 1, self.top_row + 1)
            moved = True
        elif pos.y() < self.header_h and self.top_row > 0 and self._drag != "colsel":
            self.top_row -= 1
            moved = True
        if pos.x() > vw and self._drag != "rowsel":
            self.left_col = min(MAX_COLS - 1, self.left_col + 1)
            moved = True
        elif pos.x() < self.header_w and self.left_col > 0 and self._drag != "rowsel":
            self.left_col -= 1
            moved = True
        if moved:
            self._update_scrollbars()
            self._drag_update(pos)

    # ------------------------------------------------------------------ painting helpers
    def _header_font(self) -> QFont:
        key = ("__header__", self.zoom)
        f = self._font_cache.get(key)
        if f is None:
            f = QFont(self.font())
            f.setPointSizeF(max(5.0, 8.5 * self.zoom))
            self._font_cache[key] = f
        return f

    def cell_font(self, st: CellStyle) -> QFont:
        key = (st.font_family, st.font_size, st.bold, st.italic, st.underline, st.strike, self.zoom)
        f = self._font_cache.get(key)
        if f is None:
            f = QFont(st.font_family or self.doc.wb.default_font_family)
            f.setPointSizeF(max(4.0, (st.font_size or self.doc.wb.default_font_size) * self.zoom * 0.75 * 96 / 72))
            f.setBold(st.bold)
            f.setItalic(st.italic)
            f.setUnderline(st.underline)
            f.setStrikeOut(st.strike)
            self._font_cache[key] = f
        return f

    def display_of(self, r: int, c: int):
        cell = self.sheet.get(r, c)
        if cell is None:
            return None, None
        if self.show_formulas and cell.formula:
            return cell, format_value(cell.formula, "General")
        return cell, format_value(cell.value, cell.style.number_format)

    def _filter_button_rect(self, cell_rect: QRect) -> QRect:
        s = min(cell_rect.height() - 4, int(16 * self.zoom))
        return QRect(cell_rect.right() - s - 1, cell_rect.bottom() - s - 1, s, s)

    def _fill_handle_rect(self) -> Optional[QRect]:
        if len(self.sel.ranges) != 1 or self.editing:
            return None
        rng = self.sel.current
        if rng.r2 >= MAX_ROWS - 1 or rng.c2 >= MAX_COLS - 1:
            return None
        rect = self.range_rect(rng)
        s = FILL_HANDLE
        return QRect(rect.right() - s // 2, rect.bottom() - s // 2, s, s)

    # ------------------------------------------------------------------ painting
    def paintEvent(self, _event) -> None:
        p = QPainter(self.viewport())
        t = self.theme
        vw, vh = self.viewport().width(), self.viewport().height()
        p.fillRect(0, 0, vw, vh, QColor(t.grid_bg))
        rows = self.visible_rows()
        cols = self.visible_cols()
        hw, hh = self.header_w, self.header_h
        sheet = self.sheet
        p.save()
        p.setClipRect(hw, hh, vw - hw, vh - hh)

        # 1. fills
        for r, y, h in rows:
            for c, x, w in cols:
                cell = sheet.get(r, c)
                if cell is not None and cell.style.fill:
                    p.fillRect(x, y, w, h, QColor(cell.style.fill))

        # 2. gridlines
        if sheet.show_gridlines:
            p.setPen(QPen(QColor(t.grid_line), 1))
            right = cols[-1][1] + cols[-1][2] if cols else vw
            bottom = rows[-1][1] + rows[-1][2] if rows else vh
            for c, x, w in cols:
                p.drawLine(x + w - 1, hh, x + w - 1, bottom)
            for r, y, h in rows:
                p.drawLine(hw, y + h - 1, right, y + h - 1)
            # re-cover gridlines inside filled cells, like Excel
            for r, y, h in rows:
                for c, x, w in cols:
                    cell = sheet.get(r, c)
                    if cell is not None and cell.style.fill:
                        p.fillRect(x, y, w - 1, h - 1, QColor(cell.style.fill))

        # 3. text (with overflow into empty neighbours)
        col_index = {c: i for i, (c, _x, _w) in enumerate(cols)}
        for r, y, h in rows:
            occupied = {c for c, _x, _w in cols if sheet.get(r, c) is not None and
                        (sheet.get(r, c).value not in (None, "") or sheet.get(r, c).formula)}
            for c, x, w in cols:
                cell, fmt = self.display_of(r, c)
                if cell is None or not fmt.text:
                    continue
                self._draw_cell_text(p, r, c, x, y, w, h, cell, fmt, cols, col_index, occupied)

        # 4. borders and note markers
        for r, y, h in rows:
            for c, x, w in cols:
                cell = sheet.get(r, c)
                if cell is None:
                    continue
                st = cell.style
                for side, bs in (("top", st.border_top), ("bottom", st.border_bottom), ("left", st.border_left),
                                 ("right", st.border_right)):
                    if bs is not None:
                        self._draw_border(p, side, bs, x, y, w, h)
                if cell.note:
                    s = max(4, int(6 * self.zoom))
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor("#D13438"))
                    p.drawPolygon(QPolygon([QPoint(x + w - s - 1, y), QPoint(x + w - 1, y), QPoint(x + w - 1, y + s)]))
                    p.setBrush(Qt.NoBrush)

        # 5. filter buttons
        af = sheet.autofilter
        if af is not None:
            for r, y, h in rows:
                if r != af.r1:
                    continue
                for c, x, w in cols:
                    if af.c1 <= c <= af.c2:
                        self._draw_filter_button(p, self._filter_button_rect(QRect(x, y, w, h)),
                                                 c in sheet.filter_criteria)

        # 6. selection
        self._paint_selection(p)
        if self.copy_marquee is not None:
            rect = self.range_rect(self.copy_marquee).adjusted(0, 0, -1, -1)
            pen = QPen(QColor(t.selection_border), max(1, int(2 * self.zoom)), Qt.CustomDashLine)
            pen.setDashPattern([3, 3])
            pen.setDashOffset(self._marquee_offset)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawRect(rect)
        if self._fill_target is not None:
            pen = QPen(QColor(t.text_muted), 1, Qt.DashLine)
            p.setPen(pen)
            p.drawRect(self.range_rect(self._fill_target).adjusted(0, 0, -1, -1))
        p.restore()

        # 7. headers
        if self.show_headings:
            self._paint_headers(p, rows, cols)
        p.end()

    def _draw_cell_text(self, p: QPainter, r, c, x, y, w, h, cell, fmt, cols, col_index, occupied) -> None:
        st = cell.style
        font = self.cell_font(st)
        p.setFont(font)
        color = fmt.color or st.color
        if color is None:
            color = self.theme.text if not st.fill else "#000000"
            if st.fill and self.theme.dark and QColor(st.fill).lightness() < 110:
                color = self.theme.text
        p.setPen(QColor(color))
        pad = max(2, int(3 * self.zoom)) + int(st.indent * 9 * self.zoom)
        text = fmt.text
        is_num = fmt.is_number or isinstance(cell.value, bool)
        align = st.h_align
        if align == "general":
            align = "center" if isinstance(cell.value, bool) or (cell.value is not None and
                                                                  not isinstance(cell.value, (str, float))) \
                else ("right" if is_num else "left")
        v = {"top": Qt.AlignTop, "center": Qt.AlignVCenter, "bottom": Qt.AlignBottom}[st.v_align]
        fm = QFontMetrics(font)
        if st.wrap:
            rect = QRect(x + pad, y + 1, w - 2 * pad, h - 2)
            flags = {"left": Qt.AlignLeft, "center": Qt.AlignHCenter, "right": Qt.AlignRight}[align] | v | Qt.TextWordWrap
            p.save()
            p.setClipRect(QRect(x, y, w - 1, h - 1).intersected(p.clipBoundingRect().toRect()))
            p.drawText(rect, flags, text)
            p.restore()
            return
        tw = fm.horizontalAdvance(text)
        avail = w - 2 * pad
        if is_num and tw > avail and not self.show_formulas:
            text = "#" * max(1, avail // max(1, fm.horizontalAdvance("#")))
            tw = fm.horizontalAdvance(text)
        left, right = x, x + w
        if tw > avail and not is_num:
            # overflow into empty neighbouring cells (Excel behaviour)
            idx = col_index[c]
            if align in ("left", "center"):
                j = idx + 1
                while j < len(cols) and cols[j][0] not in occupied and right - x - 2 * pad < tw:
                    right = cols[j][1] + cols[j][2]
                    j += 1
            if align in ("right", "center"):
                j = idx - 1
                while j >= 0 and cols[j][0] not in occupied and right - left - 2 * pad < tw:
                    left = cols[j][1]
                    j -= 1
        if align == "left":
            tx = x + pad
        elif align == "right":
            tx = x + w - pad - tw
        else:
            tx = x + (w - tw) // 2
        rect = QRect(left + 1, y + 1, right - left - 2, h - 2)
        p.save()
        p.setClipRect(rect.intersected(p.clipBoundingRect().toRect()))
        baseline_rect = QRect(tx, y + 1, max(tw, 1) + 2, h - 3)
        p.drawText(baseline_rect, Qt.AlignLeft | v | Qt.TextSingleLine, text)
        p.restore()

    def _draw_border(self, p: QPainter, side: str, bs, x, y, w, h) -> None:
        width = {"thin": 1, "dashed": 1, "dotted": 1, "medium": 2, "thick": 3, "double": 3}.get(bs.style, 1)
        style = {"dashed": Qt.DashLine, "dotted": Qt.DotLine}.get(bs.style, Qt.SolidLine)
        pen = QPen(QColor(bs.color), width, style)
        pen.setCapStyle(Qt.FlatCap)
        p.setPen(pen)
        off = width // 2
        if side == "top":
            p.drawLine(x - 1, y - 1 + off, x + w - 1, y - 1 + off)
        elif side == "bottom":
            p.drawLine(x - 1, y + h - 1 - (width - 1 - off), x + w - 1, y + h - 1 - (width - 1 - off))
        elif side == "left":
            p.drawLine(x - 1 + off, y - 1, x - 1 + off, y + h - 1)
        else:
            p.drawLine(x + w - 1 - (width - 1 - off), y - 1, x + w - 1 - (width - 1 - off), y + h - 1)

    def _draw_filter_button(self, p: QPainter, rect: QRect, active: bool) -> None:
        t = self.theme
        p.setPen(QPen(QColor(t.border_strong), 1))
        p.setBrush(QColor(t.accent_soft if active else t.surface))
        p.drawRoundedRect(QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5), 2, 2)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(t.accent if active else t.icon))
        cx, cy = rect.center().x(), rect.center().y()
        s = max(2, rect.width() // 4)
        p.drawPolygon(QPolygon([QPoint(cx - s, cy - s // 2), QPoint(cx + s, cy - s // 2), QPoint(cx, cy + s // 2 + 1)]))
        p.setBrush(Qt.NoBrush)

    def _paint_selection(self, p: QPainter) -> None:
        t = self.theme
        fill = qcolor(t.selection_fill)
        multi = not self.sel.is_single_cell()
        ar, ac = self.sel.active
        active_rect = self.cell_rect(ar, ac)
        if multi:
            for rng in self.sel.ranges:
                rect = self.range_rect(rng)
                path = QPainterPath()
                path.addRect(QRectF(rect))
                if rng.contains(ar, ac):
                    hole = QPainterPath()
                    hole.addRect(QRectF(active_rect))
                    path = path.subtracted(hole)
                p.fillPath(path, fill)
        if self.editing:
            return
        bw = max(2, int(round(2 * self.zoom)))
        pen = QPen(QColor(t.selection_border), bw)
        pen.setJoinStyle(Qt.MiterJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        rect = self.range_rect(self.sel.current)
        p.drawRect(rect.adjusted(0, 0, -1, -1))
        if len(self.sel.ranges) > 1:
            p.setPen(QPen(QColor(t.selection_border), 1))
            p.drawRect(active_rect.adjusted(0, 0, -1, -1))
        fr = self._fill_handle_rect()
        if fr is not None:
            p.fillRect(fr.adjusted(-1, -1, 1, 1), QColor(t.grid_bg))
            p.fillRect(fr, QColor(t.selection_border))

    def _paint_headers(self, p: QPainter, rows, cols) -> None:
        t = self.theme
        vw, vh = self.viewport().width(), self.viewport().height()
        hw, hh = self.header_w, self.header_h
        p.setFont(self._header_font())
        sel_cols, sel_rows = set(), set()
        for rng in self.sel.ranges:
            for c, _x, _w in cols:
                if rng.c1 <= c <= rng.c2:
                    sel_cols.add(c)
            for r, _y, _h in rows:
                if rng.r1 <= r <= rng.r2:
                    sel_rows.add(r)
        full_cols, full_rows = self.sel.full_columns(), self.sel.full_rows()
        p.fillRect(hw, 0, vw - hw, hh, QColor(t.header_bg))
        p.fillRect(0, hh, hw, vh - hh, QColor(t.header_bg))
        border = QPen(QColor(t.header_border), 1)
        for c, x, w in cols:
            selected = c in sel_cols
            if selected:
                p.fillRect(x, 0, w, hh, QColor(t.accent if c in full_cols else t.header_sel_bg))
                p.fillRect(x, hh - 2, w, 2, QColor(t.selection_border))
            p.setPen(border)
            p.drawLine(x + w - 1, 0, x + w - 1, hh - 1)
            p.setPen(QColor(t.accent_text if c in full_cols else (t.header_sel_text if selected else t.header_text)))
            p.drawText(QRect(x, 0, w, hh), Qt.AlignCenter, col_to_letters(c))
        for r, y, h in rows:
            selected = r in sel_rows
            if selected:
                p.fillRect(0, y, hw, h, QColor(t.accent if r in full_rows else t.header_sel_bg))
                p.fillRect(hw - 2, y, 2, h, QColor(t.selection_border))
            p.setPen(border)
            p.drawLine(0, y + h - 1, hw - 1, y + h - 1)
            p.setPen(QColor(t.accent_text if r in full_rows else (t.header_sel_text if selected else t.header_text)))
            p.drawText(QRect(0, y, hw - 4, h), Qt.AlignRight | Qt.AlignVCenter, str(r + 1))
        p.setPen(border)
        p.drawLine(hw, hh - 1, vw, hh - 1)
        p.drawLine(hw - 1, hh, hw - 1, vh)
        # corner with the "select all" triangle
        p.fillRect(0, 0, hw, hh, QColor(t.header_bg))
        p.setPen(border)
        p.drawLine(0, hh - 1, hw - 1, hh - 1)
        p.drawLine(hw - 1, 0, hw - 1, hh - 1)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(t.border_strong))
        s = max(6, hh // 2)
        p.drawPolygon(QPolygon([QPoint(hw - 4, hh - 4), QPoint(hw - 4, hh - 4 - s), QPoint(hw - 4 - s, hh - 4)]))
        p.setBrush(Qt.NoBrush)

    def _tick_marquee(self) -> None:
        self._marquee_offset = (self._marquee_offset + 1) % 6
        if self.copy_marquee is not None:
            self.viewport().update()
        else:
            self._marquee_timer.stop()

    def set_copy_marquee(self, rng: Optional[CellRange]) -> None:
        self.copy_marquee = rng
        if rng is not None:
            self._marquee_timer.start()
        self.viewport().update()

    # ------------------------------------------------------------------ selection API
    def _after_selection(self, scroll: bool = True) -> None:
        if scroll:
            self.scroll_to(*self.sel.active)
        self.viewport().update()
        self.selectionChanged.emit()

    def select_cell(self, r: int, c: int) -> None:
        self.sel.set_cell(r, c)
        self._after_selection()

    def select_range(self, rng: CellRange, active: Optional[tuple[int, int]] = None) -> None:
        self.sel.set_range(rng, active)
        self._after_selection()

    def _focus_point(self) -> tuple[int, int]:
        """The corner of the current range that keyboard extension moves (opposite the anchor)."""
        rng = self.sel.current
        ar, ac = self.sel.anchor
        return (rng.r2 if ar == rng.r1 else rng.r1, rng.c2 if ac == rng.c1 else rng.c1)

    def _data_edge(self, r: int, c: int, dr: int, dc: int) -> tuple[int, int]:
        """Ctrl+Arrow: jump to the edge of the current data block."""
        def filled(rr, cc):
            cell = self.sheet.get(rr, cc)
            return cell is not None and (cell.value not in (None, "") or cell.formula is not None)

        max_r, max_c = self.sheet.used_bounds()
        limit_r = MAX_ROWS - 1
        limit_c = MAX_COLS - 1
        nr, nc = r + dr, c + dc
        if not (0 <= nr <= limit_r and 0 <= nc <= limit_c):
            return r, c
        if filled(r, c) and filled(nr, nc):
            while 0 <= nr + dr <= limit_r and 0 <= nc + dc <= limit_c and filled(nr + dr, nc + dc):
                nr, nc = nr + dr, nc + dc
            return nr, nc
        # skip blanks to the next filled cell, or the sheet edge
        while 0 <= nr <= limit_r and 0 <= nc <= limit_c and not filled(nr, nc):
            if (dr > 0 and nr > max_r) or (dc > 0 and nc > max_c):
                return (limit_r if dr > 0 else nr, limit_c if dc > 0 else nc)
            nr, nc = nr + dr, nc + dc
        nr = max(0, min(nr, limit_r))
        nc = max(0, min(nc, limit_c))
        return nr, nc

    def move_active(self, dr: int, dc: int, extend: bool = False, jump: bool = False) -> None:
        if extend:
            fr, fc = self._focus_point()
            if jump:
                nr, nc = self._data_edge(fr, fc, dr, dc)
            else:
                nr, nc = self._skip_hidden(fr + dr, fc + dc, dr, dc)
            self.sel.extend_to(nr, nc)
            self.viewport().update()
            self.scroll_to(nr, nc)
            self.selectionChanged.emit()
            return
        r, c = self.sel.active
        if jump:
            nr, nc = self._data_edge(r, c, dr, dc)
        else:
            nr, nc = self._skip_hidden(r + dr, c + dc, dr, dc)
        self.select_cell(nr, nc)

    def _skip_hidden(self, r: int, c: int, dr: int, dc: int) -> tuple[int, int]:
        r = max(0, min(r, MAX_ROWS - 1))
        c = max(0, min(c, MAX_COLS - 1))
        guard = 0
        while dr and r in self.sheet.hidden_rows and 0 < r < MAX_ROWS - 1 and guard < 100000:
            r += dr
            guard += 1
        while dc and c in self.sheet.hidden_cols and 0 < c < MAX_COLS - 1 and guard < 100000:
            c += dc
            guard += 1
        return r, c

    # ------------------------------------------------------------------ editing
    def begin_edit(self, initial: Optional[str] = None, f2: bool = False) -> None:
        r, c = self.sel.active
        self.editing = (r, c)
        self.edit_from_f2 = f2 or initial is None
        cell = self.sheet.get(r, c)
        st = cell.style if cell else None
        font = self.cell_font(st) if st else self.cell_font(CellStyle())
        self.editor.setFont(font)
        self.editor.setText(initial if initial is not None else (cell.input_text if cell else ""))
        self._place_editor()
        self.editor.show()
        self.editor.setFocus()
        if initial is None:
            self.editor.end(False)
        self.viewport().update()
        self.editingStateChanged.emit(True)
        self.editTextChanged.emit(self.editor.text())

    def _place_editor(self) -> None:
        if not self.editing:
            return
        r, c = self.editing
        rect = self.cell_rect(r, c)
        fm = QFontMetrics(self.editor.font())
        needed = fm.horizontalAdvance(self.editor.text() + "MM") + 6
        rect.setWidth(max(rect.width(), min(needed, self.viewport().width() - rect.x())))
        self.editor.setGeometry(rect.adjusted(1, 1, -1, -1))

    def set_editor_text(self, text: str) -> None:
        """Used by the formula bar to mirror typing into the in-cell editor."""
        if not self.editing:
            self.begin_edit(text)
        elif self.editor.text() != text:
            self.editor.setText(text)
        self._place_editor()

    def in_point_mode(self) -> bool:
        if not self.editing:
            return False
        text = self.editor.text()
        if not text.startswith("="):
            return False
        pos = self.editor.cursorPosition()
        before = text[:pos].rstrip()
        return bool(before) and before[-1] in _POINT_MODE_CHARS

    def insert_reference(self, ref: str) -> None:
        self.editor.insert(ref)
        self.editTextChanged.emit(self.editor.text())
        self.editor.setFocus()

    def commit_edit(self, move: tuple[int, int] = (1, 0), fill_selection: bool = False) -> bool:
        if not self.editing:
            return True
        r, c = self.editing
        text = self.editor.text()
        try:
            if fill_selection and not self.sel.is_single_cell():
                cells = [(rr, cc) for rng in self.sel.ranges
                         for rr, cc in self.doc._clip_to_data(self.sheet, rng).cells()]
                if (r, c) in cells:
                    cells.remove((r, c))
                cells.insert(0, (r, c))
                self.doc.set_input_many(self.sheet, cells, text)
            else:
                self.doc.set_input(self.sheet, r, c, text)
        except FormulaSyntaxError as exc:
            self.editError.emit(f"There's a problem with this formula.\n\n{exc}")
            self.editor.setFocus()
            return False
        self._end_edit()
        if fill_selection:
            self.selectionChanged.emit()
        elif not self.sel.is_single_cell() and self.sel.current.contains(r, c):
            dr, dc = move
            if self.enter_moves == "right" and dr and not dc:
                dr, dc = 0, dr
            self.sel.move_active_within(dr, dc)
            self.viewport().update()
            self.selectionChanged.emit()
        else:
            dr, dc = move
            if self.enter_moves == "right" and dr and not dc:
                dr, dc = 0, dr
            elif self.enter_moves == "none" and dr and not dc:
                dr = 0
            if dr or dc:
                self.move_active(dr, dc)
            else:
                self.selectionChanged.emit()
        self._update_scrollbars()
        return True

    def cancel_edit(self) -> None:
        if not self.editing:
            return
        self._end_edit()
        self.selectionChanged.emit()

    def _end_edit(self) -> None:
        self.editing = None
        self.editor.hide()
        self.setFocus()
        self.viewport().update()
        self.editingStateChanged.emit(False)

    # ------------------------------------------------------------------ events
    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._update_scrollbars()
        self.viewChanged.emit()

    def keyPressEvent(self, e: QKeyEvent) -> None:
        k, mods = e.key(), e.modifiers()
        shift = bool(mods & Qt.ShiftModifier)
        ctrl = bool(mods & (Qt.ControlModifier | Qt.MetaModifier))
        arrows = {Qt.Key_Up: (-1, 0), Qt.Key_Down: (1, 0), Qt.Key_Left: (0, -1), Qt.Key_Right: (0, 1)}
        if k in arrows:
            self.move_active(*arrows[k], extend=shift, jump=ctrl)
            return
        if k in (Qt.Key_Return, Qt.Key_Enter):
            dr = -1 if shift else 1
            if not self.sel.is_single_cell():
                if self.enter_moves == "right":
                    self.sel.move_active_within(0, dr)
                else:
                    self.sel.move_active_within(dr, 0)
                self.viewport().update()
                self.selectionChanged.emit()
            elif self.enter_moves == "right":
                self.move_active(0, dr)
            elif self.enter_moves == "down":
                self.move_active(dr, 0)
            return
        if k in (Qt.Key_Tab, Qt.Key_Backtab):
            d = -1 if (k == Qt.Key_Backtab or shift) else 1
            if not self.sel.is_single_cell():
                self.sel.move_active_within(0, d)
                self.viewport().update()
                self.selectionChanged.emit()
            else:
                self.move_active(0, d)
            return
        if k == Qt.Key_Home:
            if ctrl:
                self.select_cell(0, 0)
            elif shift:
                self.sel.extend_to(self._focus_point()[0], 0)
                self._after_selection()
            else:
                self.select_cell(self.sel.active[0], 0)
            return
        if k == Qt.Key_End and ctrl:
            mr, mc = self.sheet.used_bounds()
            self.select_cell(max(0, mr), max(0, mc))
            return
        if k in (Qt.Key_PageDown, Qt.Key_PageUp):
            n = max(1, len(self.visible_rows()) - 1)
            d = n if k == Qt.Key_PageDown else -n
            if mods & Qt.AltModifier:
                self.move_active(0, d // 2, extend=shift)
            else:
                r, c = self.sel.active
                self.top_row = max(0, self.top_row + d)
                if shift:
                    self.move_active(d, 0, extend=True)
                else:
                    self.select_cell(max(0, min(r + d, MAX_ROWS - 1)), c)
            return
        if k == Qt.Key_F2:
            self.begin_edit(f2=True)
            return
        if k == Qt.Key_Delete:
            self.doc.clear(self.sheet, self.sel.ranges, "contents")
            self.viewport().update()
            self.selectionChanged.emit()
            return
        if k == Qt.Key_Backspace:
            self.doc.clear(self.sheet, [CellRange.single(*self.sel.active)], "contents")
            self.begin_edit("")
            return
        if k == Qt.Key_Space and ctrl:
            c1, c2 = self.sel.current.c1, self.sel.current.c2
            self.sel.select_columns(c1, c2)
            self._after_selection(scroll=False)
            return
        if k == Qt.Key_Space and shift:
            r1, r2 = self.sel.current.r1, self.sel.current.r2
            self.sel.select_rows(r1, r2)
            self._after_selection(scroll=False)
            return
        if k == Qt.Key_Escape:
            if self.copy_marquee is not None:
                self.set_copy_marquee(None)
            self.escapePressed.emit()
            return
        text = e.text()
        if text and text.isprintable() and not ctrl and not (mods & Qt.AltModifier):
            self.begin_edit(text)
            return
        super().keyPressEvent(e)

    def inputMethodEvent(self, e) -> None:
        if e.commitString():
            self.begin_edit(e.commitString())
        else:
            super().inputMethodEvent(e)

    def mousePressEvent(self, e: QMouseEvent) -> None:
        pos = e.position().toPoint()
        hit = self.hit_test(pos)
        shift = bool(e.modifiers() & Qt.ShiftModifier)
        ctrl = bool(e.modifiers() & (Qt.ControlModifier | Qt.MetaModifier))
        right = e.button() == Qt.RightButton
        if e.button() not in (Qt.LeftButton, Qt.RightButton):
            return
        # point mode: clicking a cell while typing a formula inserts its reference
        if self.editing and hit.area == "cell" and not right and self.in_point_mode():
            self.insert_reference(cell_name(hit.row, hit.col))
            return
        if self.editing and hit.area not in ("none",):
            if not self.commit_edit(move=(0, 0)):
                return
        self.setFocus()
        if right:
            area = {"colhdr": "colhdr", "rowhdr": "rowhdr"}.get(hit.area, "cell")
            if hit.area == "cell" and not self.sel.contains(hit.row, hit.col):
                self.select_cell(hit.row, hit.col)
            elif hit.area == "colhdr" and hit.col not in self.sel.full_columns():
                self.sel.select_columns(hit.col, hit.col)
                self._after_selection(scroll=False)
            elif hit.area == "rowhdr" and hit.row not in self.sel.full_rows():
                self.sel.select_rows(hit.row, hit.row)
                self._after_selection(scroll=False)
            self.contextMenuRequested.emit(e.globalPosition().toPoint(), area)
            return
        if hit.area == "filterbtn":
            rect = self.cell_rect(hit.row, hit.col)
            self.filterButtonClicked.emit(hit.col, self.viewport().mapToGlobal(rect.bottomLeft()))
            return
        if hit.area == "corner":
            self.sel.select_all()
            self._after_selection(scroll=False)
        elif hit.area == "colresize":
            self._drag = "colresize"
            self._resize_index = hit.col
            self._resize_start = pos.x()
            self._resize_orig = self.sheet.col_width(hit.col)
        elif hit.area == "rowresize":
            self._drag = "rowresize"
            self._resize_index = hit.row
            self._resize_start = pos.y()
            self._resize_orig = self.sheet.row_height(hit.row)
        elif hit.area == "colhdr":
            if shift:
                self.sel.select_columns(self.sel.anchor[1], hit.col)
            else:
                self.sel.select_columns(hit.col, hit.col, add=ctrl)
            self._drag = "colsel"
            self._drag_origin = (0, self.sel.anchor[1])
            self._after_selection(scroll=False)
        elif hit.area == "rowhdr":
            if shift:
                self.sel.select_rows(self.sel.anchor[0], hit.row)
            else:
                self.sel.select_rows(hit.row, hit.row, add=ctrl)
            self._drag = "rowsel"
            self._drag_origin = (self.sel.anchor[0], 0)
            self._after_selection(scroll=False)
        elif hit.area == "fill":
            self._drag = "fill"
            self._fill_target = self.sel.current
        elif hit.area == "cell":
            if shift:
                self.sel.extend_to(hit.row, hit.col)
            elif ctrl:
                self.sel.add_cell(hit.row, hit.col)
            else:
                self.sel.set_cell(hit.row, hit.col)
            self._drag = "cellsel"
            self.viewport().update()
            self.selectionChanged.emit()
        self._last_mouse = pos

    def mouseMoveEvent(self, e: QMouseEvent) -> None:
        pos = e.position().toPoint()
        self._last_mouse = pos
        if not self._drag:
            hit = self.hit_test(pos)
            cursor = {"colresize": Qt.SplitHCursor, "rowresize": Qt.SplitVCursor, "fill": Qt.CrossCursor,
                      "filterbtn": Qt.PointingHandCursor}.get(hit.area)
            if cursor is None:
                self.viewport().unsetCursor()
            else:
                self.viewport().setCursor(cursor)
            if hit.area == "cell":
                cell = self.sheet.get(hit.row, hit.col)
                if cell is not None and cell.note:
                    QToolTip.showText(e.globalPosition().toPoint(), cell.note, self.viewport())
                elif cell is not None and cell.error_detail:
                    QToolTip.showText(e.globalPosition().toPoint(), cell.error_detail, self.viewport())
                else:
                    QToolTip.hideText()
            return
        self._drag_update(pos)
        vw, vh = self.viewport().width(), self.viewport().height()
        outside = pos.x() > vw or pos.y() > vh or pos.x() < self.header_w or pos.y() < self.header_h
        if outside and self._drag in ("cellsel", "colsel", "rowsel", "fill"):
            if not self._autoscroll.isActive():
                self._autoscroll.start()
        else:
            self._autoscroll.stop()

    def _drag_update(self, pos: QPoint) -> None:
        if self._drag == "colresize":
            new_w = max(0, int(self._resize_orig + (pos.x() - self._resize_start) / self.zoom))
            self.sheet.col_widths[self._resize_index] = new_w  # live preview; committed on release
            self.viewport().update()
        elif self._drag == "rowresize":
            new_h = max(0, int(self._resize_orig + (pos.y() - self._resize_start) / self.zoom))
            self.sheet.row_heights[self._resize_index] = new_h
            self.viewport().update()
        elif self._drag == "cellsel":
            r, c = self.cell_at(pos)
            self.sel.extend_to(r, c)
            self.viewport().update()
            self.selectionChanged.emit()
        elif self._drag == "colsel":
            _, c = self.cell_at(pos)
            self.sel.ranges[-1] = CellRange.of(0, self.sel.anchor[1], MAX_ROWS - 1, c)
            self.viewport().update()
            self.selectionChanged.emit()
        elif self._drag == "rowsel":
            r, _ = self.cell_at(pos)
            self.sel.ranges[-1] = CellRange.of(self.sel.anchor[0], 0, r, MAX_COLS - 1)
            self.viewport().update()
            self.selectionChanged.emit()
        elif self._drag == "fill":
            src = self.sel.current
            r, c = self.cell_at(pos)
            dr = r - src.r2 if r > src.r2 else (r - src.r1 if r < src.r1 else 0)
            dc = c - src.c2 if c > src.c2 else (c - src.c1 if c < src.c1 else 0)
            if abs(dr) >= abs(dc):
                tgt = CellRange.of(min(src.r1, r), src.c1, max(src.r2, r), src.c2)
            else:
                tgt = CellRange.of(src.r1, min(src.c1, c), src.r2, max(src.c2, c))
            self._fill_target = tgt
            self.viewport().update()

    def mouseReleaseEvent(self, e: QMouseEvent) -> None:
        drag, self._drag = self._drag, None
        self._autoscroll.stop()
        if drag in ("cellsel", "colsel", "rowsel"):
            self.selectionFinished.emit()
        if drag == "colresize":
            i = self._resize_index
            new = self.sheet.col_widths.get(i)
            # restore then commit through the document so the change is undoable
            if self._resize_orig == 64:
                self.sheet.col_widths.pop(i, None)
            else:
                self.sheet.col_widths[i] = self._resize_orig
            cols = sorted(self.sel.full_columns()) if i in self.sel.full_columns() else [i]
            if new is not None and new != self._resize_orig:
                self.doc.set_col_widths(self.sheet, cols, new)
            self.refresh()
        elif drag == "rowresize":
            i = self._resize_index
            new = self.sheet.row_heights.get(i)
            if self._resize_orig == 20:
                self.sheet.row_heights.pop(i, None)
            else:
                self.sheet.row_heights[i] = self._resize_orig
            rows = sorted(self.sel.full_rows()) if i in self.sel.full_rows() else [i]
            if new is not None and new != self._resize_orig:
                self.doc.set_row_heights(self.sheet, rows, new)
            self.refresh()
        elif drag == "fill":
            tgt, self._fill_target = self._fill_target, None
            if tgt is not None and tgt != self.sel.current:
                self.doc.autofill(self.sheet, self.sel.current, tgt)
                self.sel.set_range(tgt, self.sel.active)
                self.selectionChanged.emit()
            self.viewport().update()

    def mouseDoubleClickEvent(self, e: QMouseEvent) -> None:
        hit = self.hit_test(e.position().toPoint())
        if hit.area == "colresize":
            cols = sorted(self.sel.full_columns()) if hit.col in self.sel.full_columns() else [hit.col]
            self.autofit_columns(cols)
        elif hit.area == "rowresize":
            rows = sorted(self.sel.full_rows()) if hit.row in self.sel.full_rows() else [hit.row]
            self.doc.set_row_heights(self.sheet, rows, None)
            self.refresh()
        elif hit.area == "cell":
            self.begin_edit(f2=True)
        elif hit.area == "fill":
            self._fill_down_to_neighbour()

    def _fill_down_to_neighbour(self) -> None:
        """Double-click the fill handle: fill down as far as the adjacent column has data."""
        src = self.sel.current
        neighbour = src.c1 - 1 if src.c1 > 0 else src.c2 + 1
        r = src.r2
        while self.sheet.get(r + 1, neighbour) is not None and self.sheet.value(r + 1, neighbour) is not None:
            r += 1
        if r > src.r2:
            tgt = CellRange(src.r1, src.c1, r, src.c2)
            self.doc.autofill(self.sheet, src, tgt)
            self.sel.set_range(tgt, self.sel.active)
            self.selectionChanged.emit()
            self.viewport().update()

    def autofit_columns(self, cols: list[int]) -> None:
        widths = {}
        for c in cols:
            best = 0
            for (r, cc), cell in self.sheet.cells.items():
                if cc != c:
                    continue
                _, fmt = self.display_of(r, c)
                if fmt and fmt.text:
                    fm = QFontMetrics(self.cell_font(cell.style))
                    best = max(best, int(fm.horizontalAdvance(fmt.text) / self.zoom) + 10)
            widths[c] = best if best else None
        if not widths:
            return
        with self.doc.group("AutoFit Column Width"):
            for c, w in widths.items():
                self.doc.set_col_widths(self.sheet, [c], w)
        self.refresh()

    def wheelEvent(self, e: QWheelEvent) -> None:
        delta = e.angleDelta()
        if e.modifiers() & Qt.ControlModifier:
            step = 10 if delta.y() > 0 else -10
            self.set_zoom(int(round(self.zoom * 100)) + step)
            return
        if delta.y() and not (e.modifiers() & Qt.ShiftModifier):
            rows = -int(delta.y() / 120 * 3) or (-1 if delta.y() > 0 else 1)
            self.verticalScrollBar().setValue(max(0, self.top_row + rows))
        dx = delta.x() or (delta.y() if e.modifiers() & Qt.ShiftModifier else 0)
        if dx:
            cols = -int(dx / 120 * 2) or (-1 if dx > 0 else 1)
            self.horizontalScrollBar().setValue(max(0, self.left_col + cols))

    def viewportEvent(self, e) -> bool:
        if e.type() == QEvent.ToolTip:
            hit = self.hit_test(e.pos())
            cell = self.sheet.get(hit.row, hit.col) if hit.area == "cell" else None
            if cell is not None and cell.note:
                QToolTip.showText(e.globalPos(), f"{cell_name(hit.row, hit.col)}\n{cell.note}", self.viewport())
            else:
                QToolTip.hideText()
                e.ignore()
            return True
        return super().viewportEvent(e)

    def event(self, e) -> bool:
        # let Tab reach keyPressEvent instead of moving focus between widgets
        if e.type() == QEvent.KeyPress and e.key() in (Qt.Key_Tab, Qt.Key_Backtab) and not self.editing:
            self.keyPressEvent(e)
            return True
        return super().event(e)

    def sizeHint(self) -> QSize:
        return QSize(900, 600)
