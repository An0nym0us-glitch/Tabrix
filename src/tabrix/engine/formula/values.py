"""Value types and coercion rules shared by the formula evaluator and functions.

Scalar values are: ``float`` (all numbers), ``str``, ``bool``, ``None`` (blank)
and :class:`ErrorValue`. Ranges are passed to functions as :class:`RangeValue`.
"""
from __future__ import annotations

import datetime as _dt
import math
from typing import Any, Callable, Iterator, Optional

from tabrix.engine.address import CellRange


class ErrorValue:
    """A spreadsheet error such as ``#DIV/0!``. Instances are singletons."""
    _registry: dict[str, "ErrorValue"] = {}

    def __new__(cls, code: str):
        inst = cls._registry.get(code)
        if inst is None:
            inst = super().__new__(cls)
            inst.code = code
            cls._registry[code] = inst
        return inst

    code: str

    def __repr__(self) -> str:
        return f"ErrorValue({self.code!r})"

    def __str__(self) -> str:
        return self.code


ERR_DIV0 = ErrorValue("#DIV/0!")
ERR_VALUE = ErrorValue("#VALUE!")
ERR_REF = ErrorValue("#REF!")
ERR_NAME = ErrorValue("#NAME?")
ERR_NA = ErrorValue("#N/A")
ERR_NUM = ErrorValue("#NUM!")
ERR_NULL = ErrorValue("#NULL!")
ALL_ERRORS = {e.code: e for e in (ERR_DIV0, ERR_VALUE, ERR_REF, ERR_NAME, ERR_NA, ERR_NUM, ERR_NULL)}


class FormulaError(Exception):
    """Raised inside evaluation to short-circuit with an error value."""

    def __init__(self, error: ErrorValue):
        super().__init__(error.code)
        self.error = error


class RangeValue:
    """A lazily-read rectangular block of cells on one sheet."""

    def __init__(self, sheet_name: str, rng: CellRange,
                 getter: Callable[[int, int], Any],
                 sparse_iter: Callable[[CellRange], Iterator[tuple[int, int, Any]]],
                 used_bounds: Callable[[], tuple[int, int]]):
        self.sheet_name = sheet_name
        self.range = rng
        self._get = getter
        self._iter = sparse_iter
        self._used_bounds = used_bounds

    @property
    def rows(self) -> int:
        return self.range.rows

    @property
    def cols(self) -> int:
        return self.range.cols

    def get(self, i: int, j: int) -> Any:
        """Value at offset (i, j) inside the range."""
        return self._get(self.range.r1 + i, self.range.c1 + j)

    def iter_values(self) -> Iterator[Any]:
        """Non-blank values in row-major order (sparse; efficient for A:A)."""
        for _r, _c, v in self._iter(self.range):
            yield v

    def effective_rows(self) -> int:
        """Rows that can contain data (clips whole-column references)."""
        max_r, _ = self._used_bounds()
        return max(0, min(self.range.r2, max_r) - self.range.r1 + 1)

    def effective_cols(self) -> int:
        _, max_c = self._used_bounds()
        return max(0, min(self.range.c2, max_c) - self.range.c1 + 1)

    def to_2d(self) -> list[list[Any]]:
        return [[self.get(i, j) for j in range(self.effective_cols())] for i in range(self.effective_rows())]

    def column(self, j: int) -> list[Any]:
        return [self.get(i, j) for i in range(self.effective_rows())]

    def row(self, i: int) -> list[Any]:
        return [self.get(i, j) for j in range(self.effective_cols())]


# --------------------------------------------------------------------------- coercion

def is_error(v: Any) -> bool:
    return isinstance(v, ErrorValue)


def parse_number_text(s: str) -> Optional[float]:
    """Parse text the way Excel coerces strings in arithmetic ("1,234", "50%")."""
    t = s.strip()
    if not t:
        return None
    pct = t.endswith("%")
    if pct:
        t = t[:-1].strip()
    t = t.replace(",", "")
    for sym in ("$", "€", "£", "¥", "₹"):
        t = t.replace(sym, "")
    try:
        v = float(t)
    except ValueError:
        return None
    if math.isnan(v) or math.isinf(v):
        return None
    return v / 100 if pct else v


def to_number(v: Any) -> float:
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        return float(v)
    if v is None:
        return 0.0
    if isinstance(v, ErrorValue):
        raise FormulaError(v)
    if isinstance(v, str):
        n = parse_number_text(v)
        if n is None:
            d = parse_date_text(v)
            if d is not None:
                return d
            raise FormulaError(ERR_VALUE)
        return n
    raise FormulaError(ERR_VALUE)


def format_general_number(x: float) -> str:
    if x == 0:
        return "0"
    if float(x).is_integer() and abs(x) < 1e15:
        return str(int(x))
    s = f"{x:.15g}"
    if "e" in s:
        mant, exp = s.split("e")
        exp_i = int(exp)
        return f"{mant}E{'+' if exp_i >= 0 else '-'}{abs(exp_i):02d}"
    return s


def to_text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        return format_general_number(float(v))
    if isinstance(v, ErrorValue):
        raise FormulaError(v)
    return str(v)


def to_bool(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    if v is None:
        return False
    if isinstance(v, ErrorValue):
        raise FormulaError(v)
    if isinstance(v, str):
        u = v.strip().upper()
        if u == "TRUE":
            return True
        if u == "FALSE":
            return False
    raise FormulaError(ERR_VALUE)


def _type_rank(v: Any) -> int:
    # Excel sort/compare order: numbers < text < logical
    if isinstance(v, bool):
        return 2
    if isinstance(v, str):
        return 1
    return 0


def compare(a: Any, b: Any) -> int:
    """Excel-style comparison returning -1, 0 or 1. Blank behaves like 0 / ""."""
    if isinstance(a, ErrorValue):
        raise FormulaError(a)
    if isinstance(b, ErrorValue):
        raise FormulaError(b)
    if a is None:
        a = "" if isinstance(b, str) else (False if isinstance(b, bool) else 0.0)
    if b is None:
        b = "" if isinstance(a, str) else (False if isinstance(a, bool) else 0.0)
    ra, rb = _type_rank(a), _type_rank(b)
    if ra != rb:
        return -1 if ra < rb else 1
    if isinstance(a, str):
        a, b = a.lower(), b.lower()
    if a < b:
        return -1
    if a > b:
        return 1
    return 0


# --------------------------------------------------------------------------- dates
# Excel 1900 date system (including the historical 1900-02-29 quirk).

_EPOCH = _dt.date(1899, 12, 30)


def date_to_serial(d: _dt.date | _dt.datetime) -> float:
    if isinstance(d, _dt.datetime):
        days = (d.date() - _EPOCH).days
        frac = (d.hour * 3600 + d.minute * 60 + d.second + d.microsecond / 1e6) / 86400
    else:
        days = (d - _EPOCH).days
        frac = 0.0
    if days < 61:  # dates before 1900-03-01 are shifted by Excel's leap-year bug
        days -= 1
    return float(days) + frac


def serial_to_datetime(serial: float) -> _dt.datetime:
    if serial < 0 or serial > 2958465:
        raise FormulaError(ERR_NUM)
    days = int(math.floor(serial))
    frac = serial - days
    if days < 61:
        days += 1
    base = _dt.datetime.combine(_EPOCH, _dt.time()) + _dt.timedelta(days=days)
    secs = round(frac * 86400)
    return base + _dt.timedelta(seconds=secs)


_DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%d-%b-%Y", "%d-%b-%y", "%d %b %Y", "%b %d, %Y",
                 "%d %B %Y", "%B %d, %Y", "%Y/%m/%d")
_DATETIME_FORMATS = ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%m/%d/%Y %H:%M", "%m/%d/%Y %H:%M:%S")
_TIME_FORMATS = ("%H:%M", "%H:%M:%S", "%I:%M %p", "%I:%M:%S %p")


def parse_date_text(s: str) -> Optional[float]:
    t = s.strip()
    for fmt in _DATE_FORMATS:
        try:
            return date_to_serial(_dt.datetime.strptime(t, fmt).date())
        except ValueError:
            pass
    for fmt in _DATETIME_FORMATS:
        try:
            return date_to_serial(_dt.datetime.strptime(t, fmt))
        except ValueError:
            pass
    for fmt in _TIME_FORMATS:
        try:
            tm = _dt.datetime.strptime(t, fmt)
            return (tm.hour * 3600 + tm.minute * 60 + tm.second) / 86400
        except ValueError:
            pass
    return None
