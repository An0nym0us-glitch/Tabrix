"""Status bar: mode, selection statistics, AI model indicator and zoom."""
from __future__ import annotations

import math

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QSlider, QStatusBar, QToolButton, QWidget

from tabrix.engine.address import CellRange
from tabrix.engine.formula.values import format_general_number
from tabrix.engine.sheet import Sheet

from .icons import set_button_icon


class StatusBar(QStatusBar):
    zoomRequested = Signal(int)
    aiClicked = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setSizeGripEnabled(False)
        self.mode = QLabel("Ready")
        self.addWidget(self.mode)
        self.message = QLabel("")
        self.addWidget(self.message, 1)
        self.stats = QLabel("")
        self.addPermanentWidget(self.stats)
        self.ai = QToolButton()
        self.ai.setAutoRaise(True)
        set_button_icon(self.ai, "sparkles")
        self.ai.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.ai.setToolTip("TABRIX AI model status")
        self.ai.clicked.connect(self.aiClicked.emit)
        self.addPermanentWidget(self.ai)
        out_btn = QToolButton()
        out_btn.setAutoRaise(True)
        set_button_icon(out_btn, "minus")
        out_btn.clicked.connect(lambda: self.zoomRequested.emit(max(10, self.slider.value() - 10)))
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(10, 400)
        self.slider.setValue(100)
        self.slider.setFixedWidth(110)
        self.slider.valueChanged.connect(self._slider)
        in_btn = QToolButton()
        in_btn.setAutoRaise(True)
        set_button_icon(in_btn, "plus")
        in_btn.clicked.connect(lambda: self.zoomRequested.emit(min(400, self.slider.value() + 10)))
        self.zoom_label = QLabel("100%")
        self.zoom_label.setMinimumWidth(42)
        for w in (out_btn, self.slider, in_btn, self.zoom_label):
            self.addPermanentWidget(w)
        self._block = False

    def _slider(self, v: int) -> None:
        if not self._block:
            self.zoomRequested.emit(v)

    def set_zoom(self, percent: int) -> None:
        self._block = True
        self.slider.setValue(percent)
        self._block = False
        self.zoom_label.setText(f"{percent}%")

    def set_mode(self, text: str) -> None:
        self.mode.setText(text)

    def set_ai_status(self, text: str, tooltip: str) -> None:
        self.ai.setText(text)
        self.ai.setToolTip(tooltip)

    def update_stats(self, sheet: Sheet, ranges: list[CellRange]) -> None:
        """Average / Count / Sum of the selection, like Excel (only for multi-cell selections)."""
        if len(ranges) == 1 and ranges[0].area == 1:
            self.stats.setText("")
            return
        count = 0
        nums: list[float] = []
        seen = set()
        for rng in ranges:
            for r, c, cell in sheet.iter_range(rng):
                if (r, c) in seen:
                    continue
                seen.add((r, c))
                v = cell.value
                if v is None or v == "":
                    continue
                count += 1
                if isinstance(v, float) and not isinstance(v, bool) and math.isfinite(v):
                    nums.append(v)
        if count < 2 and not nums:
            self.stats.setText("" if count == 0 else f"Count: {count}")
            return
        parts = []
        if nums:
            parts.append(f"Average: {format_general_number(round(sum(nums) / len(nums), 10))}")
        parts.append(f"Count: {count}")
        if nums:
            parts.append(f"Sum: {format_general_number(round(math.fsum(nums), 10))}")
        self.stats.setText("     ".join(parts))
