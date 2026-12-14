"""Evaluates a parsed formula AST against an :class:`EvalContext`."""
from __future__ import annotations

import math
from typing import Any, Protocol

from tabrix.engine.address import CellRange

from . import functions as F
from .parser import Binary, Bool, Err, Func, Missing, Name, Node, Num, Percent, Ref, Str, Unary
from .values import (ALL_ERRORS, ERR_DIV0, ERR_NAME, ERR_NUM, ERR_REF, ERR_VALUE, ErrorValue, FormulaError,
                     RangeValue, compare, to_number, to_text)


class EvalContext(Protocol):
    def cell_value(self, sheet: str | None, row: int, col: int) -> Any: ...
    def range_value(self, sheet: str | None, rng: CellRange) -> RangeValue: ...


class Evaluator:
    def __init__(self, ctx: EvalContext):
        self.ctx = ctx

    def evaluate(self, node: Node) -> Any:
        """Evaluate to a scalar. Errors are returned as ErrorValue, never raised."""
        try:
            v = self._eval(node)
            if isinstance(v, RangeValue):
                v = F._scalar(v)
            if v is F.MISSING:
                return 0.0
            if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
                return ERR_NUM
            return v
        except FormulaError as exc:
            return exc.error
        except RecursionError:
            return ERR_VALUE
        except (ZeroDivisionError,):
            return ERR_DIV0
        except (ValueError, TypeError, OverflowError, IndexError):
            return ERR_VALUE

    # ------------------------------------------------------------------ internals
    def _eval(self, node: Node) -> Any:
        t = type(node)
        if t is Num:
            return node.value
        if t is Str:
            return node.value
        if t is Bool:
            return node.value
        if t is Err:
            return ALL_ERRORS.get(node.code, ERR_VALUE)
        if t is Ref:
            ref = node.ref
            if ref.is_single:
                v = self.ctx.cell_value(ref.sheet, ref.r1, ref.c1)
            else:
                v = self.ctx.range_value(ref.sheet, CellRange.of(ref.r1, ref.c1, ref.r2, ref.c2))
            return v
        if t is Missing:
            return F.MISSING
        if t is Name:
            raise FormulaError(ERR_NAME)
        if t is Unary:
            x = to_number(self._scalar(node.operand))
            return -x if node.op == "-" else x
        if t is Percent:
            return to_number(self._scalar(node.operand)) / 100.0
        if t is Binary:
            return self._binary(node)
        if t is Func:
            return self._call(node)
        raise FormulaError(ERR_VALUE)

    def _scalar(self, node: Node) -> Any:
        v = self._eval(node)
        if isinstance(v, RangeValue):
            v = F._scalar(v)
        if isinstance(v, ErrorValue):
            raise FormulaError(v)
        return None if v is F.MISSING else v

    def _binary(self, node: Binary) -> Any:
        op = node.op
        a = self._scalar(node.left)
        b = self._scalar(node.right)
        if op == "&":
            return to_text(a) + to_text(b)
        if op in ("=", "<>", "<", ">", "<=", ">="):
            c = compare(a, b)
            return {"=": c == 0, "<>": c != 0, "<": c < 0, ">": c > 0, "<=": c <= 0, ">=": c >= 0}[op]
        x, y = to_number(a), to_number(b)
        if op == "+":
            return x + y
        if op == "-":
            return x - y
        if op == "*":
            return x * y
        if op == "/":
            if y == 0:
                raise FormulaError(ERR_DIV0)
            return x / y
        if op == "^":
            if x == 0 and y < 0:
                raise FormulaError(ERR_DIV0)
            try:
                r = x ** y
            except OverflowError:
                raise FormulaError(ERR_NUM)
            if isinstance(r, complex):
                raise FormulaError(ERR_NUM)
            return r
        raise FormulaError(ERR_VALUE)

    def _call(self, node: Func) -> Any:
        spec = F.REGISTRY.get(node.name)
        if spec is None:
            raise FormulaError(ERR_NAME)
        n = len(node.args)
        if n < spec.min_args or (spec.max_args is not None and n > spec.max_args):
            raise FormulaError(ERR_VALUE)
        if spec.lazy:
            thunks = [self._thunk(a) for a in node.args]
            result = spec.impl(*thunks)
        else:
            args = []
            for a in node.args:
                v = self._eval(a)
                args.append(v)
            # propagate direct error arguments (errors inside ranges are handled by functions)
            for v in args:
                if isinstance(v, ErrorValue):
                    raise FormulaError(v)
            result = spec.impl(*args)
        if isinstance(result, int) and not isinstance(result, bool):
            result = float(result)
        return result

    def _thunk(self, node: Node):
        def thunk():
            v = self._eval(node)
            if isinstance(v, ErrorValue):
                raise FormulaError(v)
            return v
        return thunk


def referenced_functions(node: Node) -> set[str]:
    from .parser import walk
    return {n.name for n in walk(node) if isinstance(n, Func)}


def is_volatile(node: Node) -> bool:
    return any(F.REGISTRY.get(name) is not None and F.REGISTRY[name].volatile for name in referenced_functions(node))


def unsupported_functions(node: Node) -> set[str]:
    return {name for name in referenced_functions(node) if name not in F.REGISTRY}
