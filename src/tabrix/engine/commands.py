"""Undo/redo: commands and the undo stack.

Every user-visible change to a document goes through a :class:`Command` so it
can be undone. Cell edits store before/after copies of only the touched cells;
structural edits (inserting rows, deleting sheets, sorting...) store cheap
snapshots of the affected sheets' cell dictionaries.
"""
from __future__ import annotations

import logging
from typing import Callable, Optional

from .sheet import Cell, Sheet
from .workbook import Workbook

log = logging.getLogger(__name__)

CellKey = tuple[int, int, int]  # sheet id, row, col


class Command:
    label = "Edit"

    def apply(self, wb: Workbook) -> None:
        raise NotImplementedError

    def revert(self, wb: Workbook) -> None:
        raise NotImplementedError


class CellsChange(Command):
    def __init__(self, label: str, changes: dict[CellKey, tuple[Optional[Cell], Optional[Cell]]]):
        self.label = label
        self.changes = changes

    def _set(self, wb: Workbook, which: int) -> None:
        with wb.batch():
            for (sid, r, c), pair in self.changes.items():
                sheet = wb.sheet_by_id(sid)
                if sheet is not None:
                    wb.set_cell(sheet, r, c, pair[which])

    def apply(self, wb: Workbook) -> None:
        self._set(wb, 1)

    def revert(self, wb: Workbook) -> None:
        self._set(wb, 0)


def _snapshot_sheet(s: Sheet) -> dict:
    return {
        "cells": dict(s.cells), "col_widths": dict(s.col_widths), "row_heights": dict(s.row_heights),
        "hidden_rows": set(s.hidden_rows), "hidden_cols": set(s.hidden_cols), "merged": list(s.merged),
        "autofilter": s.autofilter, "filter_criteria": {k: set(v) for k, v in s.filter_criteria.items()},
        "show_gridlines": s.show_gridlines, "tab_color": s.tab_color, "name": s.name,
        "charts": list(s.charts),
    }


def _restore_sheet(s: Sheet, snap: dict) -> None:
    s.cells = dict(snap["cells"])
    s.col_widths = dict(snap["col_widths"])
    s.row_heights = dict(snap["row_heights"])
    s.hidden_rows = set(snap["hidden_rows"])
    s.hidden_cols = set(snap["hidden_cols"])
    s.merged = list(snap["merged"])
    s.autofilter = snap["autofilter"]
    s.filter_criteria = {k: set(v) for k, v in snap["filter_criteria"].items()}
    s.show_gridlines = snap["show_gridlines"]
    s.tab_color = snap["tab_color"]
    s.name = snap["name"]
    s.charts = list(snap["charts"])


class Snapshot(Command):
    """Generic command for structural edits: snapshots the whole workbook layout.

    Cell objects are shared between snapshots (edits always replace Cell
    objects rather than mutating formulas), so a snapshot costs one dict copy
    per sheet, not a deep copy of every cell.
    """

    def __init__(self, label: str, wb: Workbook):
        self.label = label
        self.before = self._capture(wb)
        self.after: Optional[dict] = None

    @staticmethod
    def _capture(wb: Workbook) -> dict:
        return {"order": list(wb.sheets), "sheets": {s.id: _snapshot_sheet(s) for s in wb.sheets}}

    def finish(self, wb: Workbook) -> "Snapshot":
        self.after = self._capture(wb)
        return self

    @staticmethod
    def _restore(wb: Workbook, state: dict) -> None:
        wb.sheets = list(state["order"])
        for s in wb.sheets:
            _restore_sheet(s, state["sheets"][s.id])
        wb.rebuild()

    def apply(self, wb: Workbook) -> None:
        assert self.after is not None
        self._restore(wb, self.after)

    def revert(self, wb: Workbook) -> None:
        self._restore(wb, self.before)


class Composite(Command):
    """Several commands undone and redone as one step."""

    def __init__(self, label: str, commands: list[Command]):
        self.label = label
        self.commands = commands

    def apply(self, wb: Workbook) -> None:
        for cmd in self.commands:
            cmd.apply(wb)

    def revert(self, wb: Workbook) -> None:
        for cmd in reversed(self.commands):
            cmd.revert(wb)


class UndoStack:
    def __init__(self, wb: Workbook, limit: int = 200):
        self.wb = wb
        self.limit = limit
        self._done: list[Command] = []
        self._undone: list[Command] = []
        self._clean_marker: Optional[int] = 0  # len(_done) at last save; None = unreachable
        self.listeners: list[Callable[[], None]] = []
        self._groups: list[tuple[str, list[Command]]] = []

    def begin_group(self, label: str) -> None:
        self._groups.append((label, []))

    def end_group(self, commit: bool = True) -> None:
        label, cmds = self._groups.pop()
        if not commit:
            for cmd in reversed(cmds):
                cmd.revert(self.wb)
            return
        if cmds:
            self.push(Composite(label, cmds))

    def _notify(self) -> None:
        for cb in list(self.listeners):
            try:
                cb()
            except Exception:  # a listener must never break editing
                log.exception("Undo listener failed")

    def push(self, cmd: Command) -> None:
        """Record a command that has already been applied."""
        if self._groups:
            self._groups[-1][1].append(cmd)
            return
        self._done.append(cmd)
        self._undone.clear()
        if self._clean_marker is not None and self._clean_marker >= len(self._done):
            self._clean_marker = None
        if len(self._done) > self.limit:
            self._done.pop(0)
            if self._clean_marker is not None:
                self._clean_marker -= 1
                if self._clean_marker < 0:
                    self._clean_marker = None
        self._notify()

    def undo(self) -> Optional[Command]:
        if not self._done:
            return None
        cmd = self._done.pop()
        cmd.revert(self.wb)
        self._undone.append(cmd)
        self._notify()
        return cmd

    def redo(self) -> Optional[Command]:
        if not self._undone:
            return None
        cmd = self._undone.pop()
        cmd.apply(self.wb)
        self._done.append(cmd)
        self._notify()
        return cmd

    @property
    def can_undo(self) -> bool:
        return bool(self._done)

    @property
    def can_redo(self) -> bool:
        return bool(self._undone)

    @property
    def undo_label(self) -> str:
        return self._done[-1].label if self._done else ""

    @property
    def redo_label(self) -> str:
        return self._undone[-1].label if self._undone else ""

    def set_clean(self) -> None:
        self._clean_marker = len(self._done)
        self._notify()

    @property
    def is_clean(self) -> bool:
        return self._clean_marker == len(self._done)

    def clear(self) -> None:
        self._done.clear()
        self._undone.clear()
        self._clean_marker = 0
        self._notify()
