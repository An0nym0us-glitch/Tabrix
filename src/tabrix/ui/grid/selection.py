"""Grid selection model: several ranges, an active cell and an anchor."""
from __future__ import annotations

from dataclasses import dataclass, field

from tabrix.engine.address import MAX_COLS, MAX_ROWS, CellRange


@dataclass
class Selection:
    ranges: list[CellRange] = field(default_factory=lambda: [CellRange(0, 0, 0, 0)])
    active: tuple[int, int] = (0, 0)
    anchor: tuple[int, int] = (0, 0)

    @property
    def current(self) -> CellRange:
        return self.ranges[-1]

    def set_cell(self, r: int, c: int) -> None:
        r, c = _clamp(r, c)
        self.ranges = [CellRange(r, c, r, c)]
        self.active = self.anchor = (r, c)

    def set_range(self, rng: CellRange, active: tuple[int, int] | None = None) -> None:
        self.ranges = [rng]
        self.active = active or (rng.r1, rng.c1)
        self.anchor = self.active

    def extend_to(self, r: int, c: int) -> None:
        """Shift+click / Shift+arrow: resize the current range from the anchor."""
        r, c = _clamp(r, c)
        ar, ac = self.anchor
        self.ranges[-1] = CellRange.of(ar, ac, r, c)

    def add_cell(self, r: int, c: int) -> None:
        """Ctrl+click: start an additional range."""
        r, c = _clamp(r, c)
        self.ranges.append(CellRange(r, c, r, c))
        self.active = self.anchor = (r, c)

    def select_columns(self, c1: int, c2: int, add: bool = False) -> None:
        rng = CellRange.of(0, c1, MAX_ROWS - 1, c2)
        if add:
            self.ranges.append(rng)
        else:
            self.ranges = [rng]
        self.active = (0, min(c1, c2))
        self.anchor = (0, c1)

    def select_rows(self, r1: int, r2: int, add: bool = False) -> None:
        rng = CellRange.of(r1, 0, r2, MAX_COLS - 1)
        if add:
            self.ranges.append(rng)
        else:
            self.ranges = [rng]
        self.active = (min(r1, r2), 0)
        self.anchor = (r1, 0)

    def select_all(self) -> None:
        self.ranges = [CellRange(0, 0, MAX_ROWS - 1, MAX_COLS - 1)]
        self.active = self.anchor = (0, 0)

    def contains(self, r: int, c: int) -> bool:
        return any(rng.contains(r, c) for rng in self.ranges)

    def is_single_cell(self) -> bool:
        return len(self.ranges) == 1 and self.current.area == 1

    def full_columns(self) -> set[int]:
        out: set[int] = set()
        for rng in self.ranges:
            if rng.r1 == 0 and rng.r2 == MAX_ROWS - 1:
                out.update(range(rng.c1, rng.c2 + 1))
        return out

    def full_rows(self) -> set[int]:
        out: set[int] = set()
        for rng in self.ranges:
            if rng.c1 == 0 and rng.c2 == MAX_COLS - 1:
                out.update(range(rng.r1, min(rng.r2, rng.r1 + 100_000) + 1))
        return out

    def move_active_within(self, dr: int, dc: int) -> None:
        """Enter/Tab inside a multi-cell selection cycles through it, like Excel."""
        rng = self.current
        r, c = self.active
        if dc:
            c += dc
            if c > rng.c2:
                c, r = rng.c1, r + 1
            elif c < rng.c1:
                c, r = rng.c2, r - 1
            if r > rng.r2:
                r = rng.r1
            elif r < rng.r1:
                r = rng.r2
        else:
            r += dr
            if r > rng.r2:
                r, c = rng.r1, c + 1
            elif r < rng.r1:
                r, c = rng.r2, c - 1
            if c > rng.c2:
                c = rng.c1
            elif c < rng.c1:
                c = rng.c2
        self.active = (r, c)


def _clamp(r: int, c: int) -> tuple[int, int]:
    return max(0, min(r, MAX_ROWS - 1)), max(0, min(c, MAX_COLS - 1))
