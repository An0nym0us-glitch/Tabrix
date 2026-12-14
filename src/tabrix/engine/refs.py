"""Rewriting references inside formula text.

All rewrites work on the token stream and splice new reference text into the
original string, so the user's spacing and casing are preserved.
"""
from __future__ import annotations

from typing import Callable, Optional

from .address import MAX_COLS, MAX_ROWS, col_to_letters, quote_sheet_name
from .formula.tokenizer import REF, RefInfo, TokenizeError, tokenize


def _cell_text(r: int, c: int, abs_r: bool, abs_c: bool) -> str:
    return f"{'$' if abs_c else ''}{col_to_letters(c)}{'$' if abs_r else ''}{r + 1}"


def ref_to_text(ref: RefInfo, sheet_text: Optional[str]) -> str:
    prefix = (sheet_text + "!") if sheet_text else ""
    if ref.kind == "cell":
        return prefix + _cell_text(ref.r1, ref.c1, ref.abs_r1, ref.abs_c1)
    if ref.kind == "range":
        return prefix + _cell_text(ref.r1, ref.c1, ref.abs_r1, ref.abs_c1) + ":" + \
            _cell_text(ref.r2, ref.c2, ref.abs_r2, ref.abs_c2)
    if ref.kind == "cols":
        return prefix + f"{'$' if ref.abs_c1 else ''}{col_to_letters(ref.c1)}:{'$' if ref.abs_c2 else ''}{col_to_letters(ref.c2)}"
    return prefix + f"{'$' if ref.abs_r1 else ''}{ref.r1 + 1}:{'$' if ref.abs_r2 else ''}{ref.r2 + 1}"


def _sheet_part(token_text: str) -> Optional[str]:
    if "!" not in token_text:
        return None
    return token_text[: token_text.rindex("!")]


def rewrite(formula: str, fn: Callable[[RefInfo, Optional[str]], Optional[str]]) -> str:
    """Apply ``fn(ref, sheet_text)`` to each reference; it returns replacement text or None to keep."""
    if not formula.startswith("="):
        return formula
    body = formula[1:]
    try:
        tokens = tokenize(body)
    except TokenizeError:
        return formula
    out, last = [], 0
    for t in tokens:
        if t.kind != REF:
            continue
        new = fn(t.ref, _sheet_part(t.text))
        if new is None:
            continue
        out.append(body[last:t.pos])
        out.append(new)
        last = t.pos + len(t.text)
    out.append(body[last:])
    return "=" + "".join(out)


def translate(formula: str, d_rows: int, d_cols: int) -> str:
    """Shift relative references by an offset (copy/paste, fill). Out-of-bounds refs become #REF!."""
    if d_rows == 0 and d_cols == 0:
        return formula

    def fn(ref: RefInfo, sheet_text):
        r1 = ref.r1 if ref.abs_r1 else ref.r1 + d_rows
        r2 = ref.r2 if ref.abs_r2 else ref.r2 + d_rows
        c1 = ref.c1 if ref.abs_c1 else ref.c1 + d_cols
        c2 = ref.c2 if ref.abs_c2 else ref.c2 + d_cols
        if ref.kind == "cols":
            r1, r2 = ref.r1, ref.r2
        if ref.kind == "rows":
            c1, c2 = ref.c1, ref.c2
        if min(r1, r2, c1, c2) < 0 or max(r1, r2) >= MAX_ROWS or max(c1, c2) >= MAX_COLS:
            return "#REF!"
        moved = RefInfo(ref.sheet, r1, c1, r2, c2, ref.abs_r1, ref.abs_c1, ref.abs_r2, ref.abs_c2, ref.kind)
        return ref_to_text(moved, sheet_text)
    return rewrite(formula, fn)


def _targets(ref: RefInfo, formula_sheet: str, target_sheet: str) -> bool:
    name = ref.sheet if ref.sheet is not None else formula_sheet
    return name.lower() == target_sheet.lower()


def shift_rows(formula: str, formula_sheet: str, target_sheet: str, at: int, count: int) -> str:
    """Adjust references after inserting (count > 0) or deleting (count < 0) rows at ``at``."""
    def fn(ref: RefInfo, sheet_text):
        if not _targets(ref, formula_sheet, target_sheet) or ref.kind == "cols":
            return None
        r1, r2 = _shift_span(ref.r1, ref.r2, at, count, MAX_ROWS)
        if r1 is None:
            return "#REF!"
        if (r1, r2) == (ref.r1, ref.r2):
            return None
        new = RefInfo(ref.sheet, r1, ref.c1, r2, ref.c2, ref.abs_r1, ref.abs_c1, ref.abs_r2, ref.abs_c2, ref.kind)
        return ref_to_text(new, sheet_text)
    return rewrite(formula, fn)


def shift_cols(formula: str, formula_sheet: str, target_sheet: str, at: int, count: int) -> str:
    def fn(ref: RefInfo, sheet_text):
        if not _targets(ref, formula_sheet, target_sheet) or ref.kind == "rows":
            return None
        c1, c2 = _shift_span(ref.c1, ref.c2, at, count, MAX_COLS)
        if c1 is None:
            return "#REF!"
        if (c1, c2) == (ref.c1, ref.c2):
            return None
        new = RefInfo(ref.sheet, ref.r1, c1, ref.r2, c2, ref.abs_r1, ref.abs_c1, ref.abs_r2, ref.abs_c2, ref.kind)
        return ref_to_text(new, sheet_text)
    return rewrite(formula, fn)


def _shift_span(a: int, b: int, at: int, count: int, limit: int):
    """Shift the inclusive span [a, b]. Returns (None, None) if it is deleted entirely."""
    if count > 0:
        if a >= at:
            a += count
        if b >= at:
            b += count
        if a >= limit:
            return None, None
        return a, min(b, limit - 1)
    n = -count
    end = at + n - 1  # deleted span [at, end]
    if b < at:
        return a, b
    if a > end:
        return a - n, b - n
    if a >= at and b <= end:
        return None, None
    new_a = a if a < at else at
    new_b = b - n if b > end else at - 1
    return new_a, new_b


def rename_sheet(formula: str, old: str, new: str) -> str:
    def fn(ref: RefInfo, sheet_text):
        if ref.sheet is None or ref.sheet.lower() != old.lower():
            return None
        return ref_to_text(ref, quote_sheet_name(new))
    return rewrite(formula, fn)


def references_sheet(formula: str, name: str) -> bool:
    found = False

    def fn(ref, _st):
        nonlocal found
        if ref.sheet is not None and ref.sheet.lower() == name.lower():
            found = True
        return None
    rewrite(formula, fn)
    return found


def invalidate_sheet(formula: str, name: str) -> str:
    """Replace references to a deleted sheet with #REF!."""
    return rewrite(formula, lambda ref, _st: "#REF!" if ref.sheet is not None and ref.sheet.lower() == name.lower()
                   else None)
