"""Workbook model and the recalculation engine.

The engine tracks, for every formula cell, which cells and ranges it reads
(its *precedents*). When cells change, only the formulas that depend on them
(transitively) are recalculated, in dependency order. Circular references are
detected; as in Excel, the cells in a cycle evaluate to 0 and are reported via
:attr:`Workbook.circular_cells`.

This module has no UI dependencies and no knowledge of the AI system.
"""
from __future__ import annotations

import logging
from collections import deque
from contextlib import contextmanager
from typing import Any, Callable, Iterable, Optional

from .address import CellRange
from .formula import Evaluator, ParseError, TokenizeError, is_volatile, parse, unsupported_functions
from .formula.parser import Node, Ref, walk
from .formula.values import ERR_NAME, ERR_REF, RangeValue
from .sheet import Cell, Sheet

log = logging.getLogger(__name__)

Key = tuple[int, int, int]  # (sheet id, row, col)


class WorkbookError(ValueError):
    pass


class _Ctx:
    """Evaluation context bound to the sheet that owns the formula."""

    def __init__(self, wb: "Workbook", sheet: Sheet):
        self.wb = wb
        self.sheet = sheet

    def _resolve(self, name: Optional[str]) -> Optional[Sheet]:
        return self.sheet if name is None else self.wb.sheet_by_name(name)

    def cell_value(self, sheet_name, r, c):
        sh = self._resolve(sheet_name)
        if sh is None:
            return ERR_REF
        return sh.value(r, c)

    def range_value(self, sheet_name, rng: CellRange):
        sh = self._resolve(sheet_name)
        if sh is None:
            return ERR_REF
        return RangeValue(sh.name, rng, sh.value,
                          lambda rr, _sh=sh: ((r, c, cell.value) for r, c, cell in _sh.iter_range(rr)
                                              if cell.value is not None),
                          sh.used_bounds)


class Workbook:
    def __init__(self, sheet_names: Iterable[str] = ("Sheet1",)):
        self.sheets: list[Sheet] = [Sheet(n) for n in sheet_names]
        self.default_font_family = "Calibri"
        self.default_font_size = 11.0
        self.circular_cells: set[Key] = set()
        self._ast: dict[Key, Node] = {}
        self._prec_cells: dict[Key, set[Key]] = {}
        self._prec_ranges: dict[Key, list[tuple[int, CellRange]]] = {}
        self._dependents: dict[Key, set[Key]] = {}
        self._range_dependents: dict[int, dict[Key, list[CellRange]]] = {}
        self._volatile: set[Key] = set()
        self._batch_depth = 0
        self._pending: set[Key] = set()
        self.listeners: list[Callable[[set[Key]], None]] = []  # notified with recalculated keys

    # ------------------------------------------------------------------ sheets
    def sheet_by_name(self, name: str) -> Optional[Sheet]:
        low = name.lower()
        for s in self.sheets:
            if s.name.lower() == low:
                return s
        return None

    def sheet_by_id(self, sid: int) -> Optional[Sheet]:
        for s in self.sheets:
            if s.id == sid:
                return s
        return None

    def unique_sheet_name(self, base: str = "Sheet") -> str:
        i = len(self.sheets) + 1
        while self.sheet_by_name(f"{base}{i}") is not None:
            i += 1
        return f"{base}{i}"

    @staticmethod
    def validate_sheet_name(name: str) -> Optional[str]:
        """Return an error message, or None if the name is valid (Excel rules)."""
        if not name or not name.strip():
            return "A sheet name cannot be blank."
        if len(name) > 31:
            return "A sheet name cannot be longer than 31 characters."
        bad = set('\\/?*[]:') & set(name)
        if bad:
            return "A sheet name cannot contain any of these characters: \\ / ? * [ ] :"
        if name.startswith("'") or name.endswith("'"):
            return "A sheet name cannot begin or end with an apostrophe."
        return None

    def add_sheet(self, name: Optional[str] = None, index: Optional[int] = None, sheet: Optional[Sheet] = None) -> Sheet:
        if sheet is None:
            name = name or self.unique_sheet_name()
            err = self.validate_sheet_name(name)
            if err:
                raise WorkbookError(err)
            if self.sheet_by_name(name):
                raise WorkbookError(f"A sheet named '{name}' already exists.")
            sheet = Sheet(name)
        self.sheets.insert(len(self.sheets) if index is None else index, sheet)
        self.rebuild()
        return sheet

    def remove_sheet(self, sheet: Sheet) -> int:
        if len(self.sheets) <= 1:
            raise WorkbookError("A workbook must contain at least one visible worksheet.")
        idx = self.sheets.index(sheet)
        self.sheets.pop(idx)
        self.rebuild()
        return idx

    def rename_sheet(self, sheet: Sheet, new_name: str) -> None:
        err = self.validate_sheet_name(new_name)
        if err:
            raise WorkbookError(err)
        other = self.sheet_by_name(new_name)
        if other is not None and other is not sheet:
            raise WorkbookError(f"A sheet named '{new_name}' already exists.")
        sheet.name = new_name
        self.rebuild()

    def move_sheet(self, sheet: Sheet, new_index: int) -> None:
        self.sheets.remove(sheet)
        self.sheets.insert(max(0, min(new_index, len(self.sheets))), sheet)

    # ------------------------------------------------------------------ cell edits
    @contextmanager
    def batch(self):
        """Defer recalculation until the outermost batch exits."""
        self._batch_depth += 1
        try:
            yield
        finally:
            self._batch_depth -= 1
            if self._batch_depth == 0 and self._pending:
                pending, self._pending = self._pending, set()
                self._recalc_from(pending)

    def set_cell(self, sheet: Sheet, r: int, c: int, cell: Optional[Cell]) -> None:
        """Replace a cell (or clear it with None) and recalculate dependents."""
        key = (sheet.id, r, c)
        self._unregister(key)
        if cell is not None:
            cell = cell.copy()
            if cell.formula is not None:
                self._register(sheet, key, cell)
        sheet.put(r, c, cell)
        self._changed({key})

    def set_value(self, sheet: Sheet, r: int, c: int, value: Any) -> None:
        """Set a literal value (keeps the existing style)."""
        old = sheet.get(r, c)
        cell = old.copy() if old else Cell()
        cell.formula, cell.value, cell.cached, cell.error_detail = None, value, None, None
        self.set_cell(sheet, r, c, cell)

    def set_formula(self, sheet: Sheet, r: int, c: int, formula: str) -> None:
        old = sheet.get(r, c)
        cell = old.copy() if old else Cell()
        cell.formula = formula if formula.startswith("=") else "=" + formula
        cell.cached, cell.error_detail = None, None
        self.set_cell(sheet, r, c, cell)

    def _changed(self, keys: set[Key]) -> None:
        if self._batch_depth:
            self._pending |= keys
        else:
            self._recalc_from(keys)

    # ------------------------------------------------------------------ dependency graph
    def _register(self, sheet: Sheet, key: Key, cell: Cell) -> None:
        try:
            ast = parse(cell.formula)
        except (ParseError, TokenizeError) as exc:
            cell.error_detail = str(exc)
            cell.value = ERR_NAME
            return
        self._ast[key] = ast
        cells: set[Key] = set()
        ranges: list[tuple[int, CellRange]] = []
        for node in walk(ast):
            if isinstance(node, Ref):
                ref = node.ref
                target = sheet if ref.sheet is None else self.sheet_by_name(ref.sheet)
                if target is None:
                    continue
                if ref.is_single:
                    cells.add((target.id, ref.r1, ref.c1))
                else:
                    ranges.append((target.id, CellRange.of(ref.r1, ref.c1, ref.r2, ref.c2)))
        self._prec_cells[key] = cells
        self._prec_ranges[key] = ranges
        for p in cells:
            self._dependents.setdefault(p, set()).add(key)
        for sid, rng in ranges:
            self._range_dependents.setdefault(sid, {}).setdefault(key, []).append(rng)
        if is_volatile(ast):
            self._volatile.add(key)

    def _unregister(self, key: Key) -> None:
        self._ast.pop(key, None)
        self._volatile.discard(key)
        self.circular_cells.discard(key)
        for p in self._prec_cells.pop(key, ()):
            deps = self._dependents.get(p)
            if deps:
                deps.discard(key)
                if not deps:
                    del self._dependents[p]
        for sid, _rng in self._prec_ranges.pop(key, ()):
            m = self._range_dependents.get(sid)
            if m:
                m.pop(key, None)

    def _direct_dependents(self, key: Key) -> set[Key]:
        out = set(self._dependents.get(key, ()))
        sid, r, c = key
        for f, rngs in self._range_dependents.get(sid, {}).items():
            for rng in rngs:
                if rng.contains(r, c):
                    out.add(f)
                    break
        return out

    def rebuild(self) -> None:
        """Re-parse every formula and recalculate the whole workbook."""
        self._ast.clear()
        self._prec_cells.clear()
        self._prec_ranges.clear()
        self._dependents.clear()
        self._range_dependents.clear()
        self._volatile.clear()
        self.circular_cells.clear()
        keys: set[Key] = set()
        for sh in self.sheets:
            for (r, c), cell in sh.cells.items():
                if cell.formula is not None:
                    cell.error_detail = None
                    key = (sh.id, r, c)
                    self._register(sh, key, cell)
                    keys.add(key)
        self._evaluate(keys)

    def recalculate_all(self) -> None:
        self._evaluate(set(self._ast))

    # ------------------------------------------------------------------ evaluation
    def _recalc_from(self, changed: set[Key]) -> None:
        dirty: set[Key] = set()
        queue = deque(changed)
        seen = set(changed)
        while queue:
            k = queue.popleft()
            if k in self._ast:
                dirty.add(k)
            for d in self._direct_dependents(k):
                if d not in seen:
                    seen.add(d)
                    queue.append(d)
        # volatile functions recalculate on every change, along with their dependents
        for v in self._volatile:
            if v not in seen:
                seen.add(v)
                queue.append(v)
        while queue:
            k = queue.popleft()
            if k in self._ast:
                dirty.add(k)
            for d in self._direct_dependents(k):
                if d not in seen:
                    seen.add(d)
                    queue.append(d)
        self._evaluate(dirty)
        if self.listeners:
            for cb in list(self.listeners):
                cb(seen)

    def _evaluate(self, dirty: set[Key]) -> None:
        if not dirty:
            return
        # edges p -> k for precedents p that are themselves dirty
        indeg = {k: 0 for k in dirty}
        out: dict[Key, list[Key]] = {}
        dirty_by_sheet: dict[int, list[Key]] = {}
        for k in dirty:
            dirty_by_sheet.setdefault(k[0], []).append(k)
        for k in dirty:
            preds: set[Key] = {p for p in self._prec_cells.get(k, ()) if p in indeg}
            for sid, rng in self._prec_ranges.get(k, ()):
                cand = dirty_by_sheet.get(sid, ())
                if rng.area <= len(cand):
                    for r, c in rng.cells():
                        p = (sid, r, c)
                        if p in indeg:
                            preds.add(p)
                else:
                    for p in cand:
                        if rng.contains(p[1], p[2]):
                            preds.add(p)
            for p in preds:
                out.setdefault(p, []).append(k)
                indeg[k] += 1
        order: list[Key] = []
        q = deque(k for k, d in indeg.items() if d == 0)
        while q:
            k = q.popleft()
            order.append(k)
            for nxt in out.get(k, ()):
                indeg[nxt] -= 1
                if indeg[nxt] == 0:
                    q.append(nxt)
        cyclic = [k for k, d in indeg.items() if d > 0]
        self.circular_cells -= dirty
        for k in cyclic:
            self.circular_cells.add(k)
            sh = self.sheet_by_id(k[0])
            cell = sh.get(k[1], k[2]) if sh else None
            if cell is not None:
                cell.value = 0.0
        if cyclic:
            log.info("Circular reference involving %d cell(s)", len(cyclic))
        for k in order:
            self._evaluate_one(k)

    def _evaluate_one(self, key: Key) -> None:
        sh = self.sheet_by_id(key[0])
        if sh is None:
            return
        cell = sh.get(key[1], key[2])
        ast = self._ast.get(key)
        if cell is None or ast is None:
            return
        missing = unsupported_functions(ast)
        if missing and cell.cached is not None:
            cell.value = cell.cached  # keep the value computed by the application that saved the file
            return
        cell.value = Evaluator(_Ctx(self, sh)).evaluate(ast)

    # ------------------------------------------------------------------ helpers
    def evaluate_expression(self, sheet: Sheet, formula: str) -> Any:
        """Evaluate a formula without storing it (used by the status bar / tools)."""
        return Evaluator(_Ctx(self, sheet)).evaluate(parse(formula))

    def describe_key(self, key: Key) -> str:
        from .address import cell_name
        sh = self.sheet_by_id(key[0])
        return f"{sh.name if sh else '?'}!{cell_name(key[1], key[2])}"
