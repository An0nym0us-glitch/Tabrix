"""Built-in worksheet functions.

Each function is registered with metadata (category, signature, description)
that the UI uses for the Insert Function dialog and that the AI layer can use
to describe the available function library to a model.

Non-lazy functions receive evaluated arguments: scalars or :class:`RangeValue`.
Lazy functions (IF, IFERROR, ...) receive zero-argument callables ("thunks")
so that unused branches are never evaluated.
"""
from __future__ import annotations

import datetime as _dt
import math
import random
import re
import statistics
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Iterator, Optional

from .values import (ERR_DIV0, ERR_NA, ERR_NUM, ERR_REF, ERR_VALUE, ErrorValue, FormulaError, RangeValue, compare,
                     date_to_serial, format_general_number, is_error, parse_number_text, serial_to_datetime, to_bool,
                     to_number, to_text)


class _MissingArg:
    def __repr__(self) -> str:
        return "MISSING"


MISSING = _MissingArg()


@dataclass(frozen=True)
class FunctionSpec:
    name: str
    impl: Callable[..., Any]
    min_args: int
    max_args: Optional[int]  # None = unlimited
    category: str
    signature: str
    description: str
    lazy: bool = False
    volatile: bool = False


REGISTRY: dict[str, FunctionSpec] = {}


def fn(name: str, min_args: int, max_args: Optional[int], category: str, signature: str, description: str,
       lazy: bool = False, volatile: bool = False):
    def deco(f):
        REGISTRY[name] = FunctionSpec(name, f, min_args, max_args, category, signature, description, lazy, volatile)
        return f
    return deco


# --------------------------------------------------------------------------- helpers

def _scalar(v: Any) -> Any:
    """Collapse a single-cell range to its value; multi-cell ranges are #VALUE!."""
    if isinstance(v, RangeValue):
        if v.rows == 1 and v.cols == 1:
            return v.get(0, 0)
        raise FormulaError(ERR_VALUE)
    if v is MISSING:
        return None
    return v


def _num(v: Any) -> float:
    v = _scalar(v)
    return to_number(v)


def _int(v: Any) -> int:
    return int(math.floor(_num(v)))


def _txt(v: Any) -> str:
    return to_text(_scalar(v))


def _bool(v: Any) -> bool:
    return to_bool(_scalar(v))


def _numbers(args: Iterable[Any]) -> Iterator[float]:
    """Numbers for SUM/AVERAGE-style aggregation (Excel rules):
    direct scalar args are coerced; values inside ranges are used only if numeric."""
    for a in args:
        if a is MISSING:
            continue
        if isinstance(a, RangeValue):
            for v in a.iter_values():
                if isinstance(v, ErrorValue):
                    raise FormulaError(v)
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    yield float(v)
        else:
            if isinstance(a, ErrorValue):
                raise FormulaError(a)
            if a is None:
                continue
            yield to_number(a)


def _all_values(args: Iterable[Any]) -> Iterator[Any]:
    for a in args:
        if isinstance(a, RangeValue):
            yield from a.iter_values()
        elif a is not MISSING:
            yield a


def _check_number(x: float) -> float:
    if math.isnan(x) or math.isinf(x):
        raise FormulaError(ERR_NUM)
    return x


_WILDCARD_CACHE: dict[str, re.Pattern] = {}


def _wildcard_regex(pattern: str) -> re.Pattern:
    rx = _WILDCARD_CACHE.get(pattern)
    if rx is None:
        out, i = [], 0
        while i < len(pattern):
            ch = pattern[i]
            if ch == "~" and i + 1 < len(pattern) and pattern[i + 1] in "*?~":
                out.append(re.escape(pattern[i + 1]))
                i += 2
                continue
            out.append(".*" if ch == "*" else "." if ch == "?" else re.escape(ch))
            i += 1
        rx = re.compile("^" + "".join(out) + "$", re.IGNORECASE | re.DOTALL)
        _WILDCARD_CACHE[pattern] = rx
    return rx


def make_criteria(crit: Any) -> Callable[[Any], bool]:
    """Build a predicate for COUNTIF/SUMIF criteria such as ">5", "<>x", "a*"."""
    crit = _scalar(crit)
    if isinstance(crit, ErrorValue):
        raise FormulaError(crit)
    if not isinstance(crit, str):
        target = crit

        def eq(v: Any) -> bool:
            if v is None or isinstance(v, ErrorValue):
                return False
            if isinstance(target, bool) or isinstance(v, bool):
                return v is target or v == target and type(v) is type(target)
            if isinstance(v, str):
                n = parse_number_text(v)
                return n is not None and n == float(target)
            return float(v) == float(target)
        return eq

    op = "="
    for candidate in ("<=", ">=", "<>", "<", ">", "="):
        if crit.startswith(candidate):
            op, crit = candidate, crit[len(candidate):]
            break
    num = parse_number_text(crit) if crit else None

    if num is not None:
        def numeric(v: Any) -> bool:
            if isinstance(v, bool) or v is None or isinstance(v, ErrorValue):
                return op == "<>"
            if isinstance(v, str):
                vn = parse_number_text(v)
                if vn is None:
                    return op == "<>"
                v = vn
            c = (v > num) - (v < num)
            return {"=": c == 0, "<>": c != 0, "<": c < 0, ">": c > 0, "<=": c <= 0, ">=": c >= 0}[op]
        return numeric

    if op in ("=", "<>"):
        if crit == "":
            return (lambda v: v is None or v == "") if op == "=" else (lambda v: not (v is None or v == ""))
        rx = _wildcard_regex(crit)

        def text_eq(v: Any) -> bool:
            if v is None or isinstance(v, ErrorValue):
                return op == "<>"
            s = to_text(v)
            return bool(rx.match(s)) == (op == "=")
        return text_eq

    def text_cmp(v: Any) -> bool:
        if not isinstance(v, str):
            return False
        c = (v.lower() > crit.lower()) - (v.lower() < crit.lower())
        return {"<": c < 0, ">": c > 0, "<=": c <= 0, ">=": c >= 0}[op]
    return text_cmp


def _pairs_for_ifs(ranges_and_criteria: list[Any]) -> list[tuple[RangeValue, Callable[[Any], bool]]]:
    pairs = []
    for k in range(0, len(ranges_and_criteria), 2):
        rng = ranges_and_criteria[k]
        if not isinstance(rng, RangeValue):
            raise FormulaError(ERR_VALUE)
        pairs.append((rng, make_criteria(ranges_and_criteria[k + 1])))
    return pairs


def _matching_offsets(rows: int, cols: int, pairs) -> Iterator[tuple[int, int]]:
    for i in range(rows):
        for j in range(cols):
            if all(pred(rng.get(i, j)) for rng, pred in pairs):
                yield i, j


# --------------------------------------------------------------------------- math

@fn("SUM", 1, None, "Math", "SUM(number1, [number2], ...)", "Adds all the numbers in a range of cells.")
def SUM(*args):
    return math.fsum(_numbers(args))


@fn("PRODUCT", 1, None, "Math", "PRODUCT(number1, [number2], ...)", "Multiplies all the numbers given as arguments.")
def PRODUCT(*args):
    p = 1.0
    seen = False
    for x in _numbers(args):
        p *= x
        seen = True
    return p if seen else 0.0


@fn("ABS", 1, 1, "Math", "ABS(number)", "Returns the absolute value of a number.")
def ABS(x):
    return abs(_num(x))


@fn("INT", 1, 1, "Math", "INT(number)", "Rounds a number down to the nearest integer.")
def INT(x):
    return float(math.floor(_num(x)))


def _round_half_away(x: float, digits: int) -> float:
    m = 10.0 ** digits
    return math.copysign(math.floor(abs(x) * m + 0.5 + 1e-9) / m, x)


@fn("ROUND", 2, 2, "Math", "ROUND(number, num_digits)", "Rounds a number to a specified number of digits.")
def ROUND(x, d):
    return _round_half_away(_num(x), _int(d))


@fn("ROUNDUP", 2, 2, "Math", "ROUNDUP(number, num_digits)", "Rounds a number up, away from zero.")
def ROUNDUP(x, d):
    x, m = _num(x), 10.0 ** _int(d)
    return math.copysign(math.ceil(round(abs(x) * m, 9)) / m, x)


@fn("ROUNDDOWN", 2, 2, "Math", "ROUNDDOWN(number, num_digits)", "Rounds a number down, toward zero.")
def ROUNDDOWN(x, d):
    x, m = _num(x), 10.0 ** _int(d)
    return math.copysign(math.floor(round(abs(x) * m, 9)) / m, x)


@fn("MOD", 2, 2, "Math", "MOD(number, divisor)", "Returns the remainder after a number is divided by a divisor.")
def MOD(x, y):
    x, y = _num(x), _num(y)
    if y == 0:
        raise FormulaError(ERR_DIV0)
    return x - y * math.floor(x / y)


@fn("POWER", 2, 2, "Math", "POWER(number, power)", "Returns the result of a number raised to a power.")
def POWER(x, y):
    try:
        return _check_number(math.pow(_num(x), _num(y)))
    except (ValueError, OverflowError):
        raise FormulaError(ERR_NUM)


@fn("SQRT", 1, 1, "Math", "SQRT(number)", "Returns a positive square root.")
def SQRT(x):
    x = _num(x)
    if x < 0:
        raise FormulaError(ERR_NUM)
    return math.sqrt(x)


@fn("EXP", 1, 1, "Math", "EXP(number)", "Returns e raised to the power of a given number.")
def EXP(x):
    try:
        return math.exp(_num(x))
    except OverflowError:
        raise FormulaError(ERR_NUM)


@fn("LN", 1, 1, "Math", "LN(number)", "Returns the natural logarithm of a number.")
def LN(x):
    x = _num(x)
    if x <= 0:
        raise FormulaError(ERR_NUM)
    return math.log(x)


@fn("LOG10", 1, 1, "Math", "LOG10(number)", "Returns the base-10 logarithm of a number.")
def LOG10(x):
    x = _num(x)
    if x <= 0:
        raise FormulaError(ERR_NUM)
    return math.log10(x)


@fn("LOG", 1, 2, "Math", "LOG(number, [base])", "Returns the logarithm of a number to the base you specify.")
def LOG(x, base=10.0):
    x, b = _num(x), (10.0 if base is MISSING else _num(base))
    if x <= 0 or b <= 0 or b == 1:
        raise FormulaError(ERR_NUM)
    return math.log(x, b)


@fn("PI", 0, 0, "Math", "PI()", "Returns the value of pi.")
def PI():
    return math.pi


@fn("SIGN", 1, 1, "Math", "SIGN(number)", "Returns the sign of a number: 1, 0 or -1.")
def SIGN(x):
    x = _num(x)
    return float((x > 0) - (x < 0))


@fn("CEILING", 1, 2, "Math", "CEILING(number, [significance])", "Rounds a number up to the nearest multiple of significance.")
def CEILING(x, s=1.0):
    x, s = _num(x), (1.0 if s is MISSING else _num(s))
    if s == 0:
        return 0.0
    return math.ceil(x / s - 1e-12) * s


@fn("FLOOR", 1, 2, "Math", "FLOOR(number, [significance])", "Rounds a number down to the nearest multiple of significance.")
def FLOOR(x, s=1.0):
    x, s = _num(x), (1.0 if s is MISSING else _num(s))
    if s == 0:
        raise FormulaError(ERR_DIV0)
    return math.floor(x / s + 1e-12) * s


@fn("RAND", 0, 0, "Math", "RAND()", "Returns a random number between 0 and 1.", volatile=True)
def RAND():
    return random.random()


@fn("RANDBETWEEN", 2, 2, "Math", "RANDBETWEEN(bottom, top)", "Returns a random integer between the numbers you specify.",
    volatile=True)
def RANDBETWEEN(a, b):
    lo, hi = math.ceil(_num(a)), math.floor(_num(b))
    if lo > hi:
        raise FormulaError(ERR_NUM)
    return float(random.randint(lo, hi))


@fn("SUMPRODUCT", 1, None, "Math", "SUMPRODUCT(array1, [array2], ...)", "Returns the sum of the products of corresponding ranges.")
def SUMPRODUCT(*arrays):
    grids = []
    for a in arrays:
        if isinstance(a, RangeValue):
            grids.append([[a.get(i, j) for j in range(a.cols)] for i in range(a.rows)])
        else:
            grids.append([[_scalar(a)]])
    shape = (len(grids[0]), len(grids[0][0]))
    if any((len(g), len(g[0])) != shape for g in grids):
        raise FormulaError(ERR_VALUE)
    total = 0.0
    for i in range(shape[0]):
        for j in range(shape[1]):
            p = 1.0
            for g in grids:
                v = g[i][j]
                if isinstance(v, ErrorValue):
                    raise FormulaError(v)
                p *= float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0
            total += p
    return total


@fn("SUMIF", 2, 3, "Math", "SUMIF(range, criteria, [sum_range])", "Adds the cells specified by a given condition.")
def SUMIF(rng, crit, sum_rng=MISSING):
    if not isinstance(rng, RangeValue):
        raise FormulaError(ERR_VALUE)
    target = rng if sum_rng is MISSING else sum_rng
    if not isinstance(target, RangeValue):
        raise FormulaError(ERR_VALUE)
    pred = make_criteria(crit)
    total = 0.0
    for i in range(rng.effective_rows()):
        for j in range(rng.cols):
            if pred(rng.get(i, j)):
                v = target.get(i, j)
                if isinstance(v, ErrorValue):
                    raise FormulaError(v)
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    total += v
    return total


@fn("SUMIFS", 3, None, "Math", "SUMIFS(sum_range, criteria_range1, criteria1, ...)", "Adds the cells that meet multiple criteria.")
def SUMIFS(sum_rng, *rc):
    if len(rc) % 2 or not isinstance(sum_rng, RangeValue):
        raise FormulaError(ERR_VALUE)
    pairs = _pairs_for_ifs(list(rc))
    total = 0.0
    for i, j in _matching_offsets(sum_rng.effective_rows(), sum_rng.cols, pairs):
        v = sum_rng.get(i, j)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            total += v
    return total


# --------------------------------------------------------------------------- statistical

@fn("AVERAGE", 1, None, "Statistical", "AVERAGE(number1, [number2], ...)", "Returns the average (arithmetic mean) of its arguments.")
def AVERAGE(*args):
    nums = list(_numbers(args))
    if not nums:
        raise FormulaError(ERR_DIV0)
    return math.fsum(nums) / len(nums)


@fn("MIN", 1, None, "Statistical", "MIN(number1, [number2], ...)", "Returns the smallest number in a set of values.")
def MIN(*args):
    nums = list(_numbers(args))
    return min(nums) if nums else 0.0


@fn("MAX", 1, None, "Statistical", "MAX(number1, [number2], ...)", "Returns the largest number in a set of values.")
def MAX(*args):
    nums = list(_numbers(args))
    return max(nums) if nums else 0.0


@fn("MEDIAN", 1, None, "Statistical", "MEDIAN(number1, [number2], ...)", "Returns the median of the given numbers.")
def MEDIAN(*args):
    nums = list(_numbers(args))
    if not nums:
        raise FormulaError(ERR_NUM)
    return float(statistics.median(nums))


@fn("MODE", 1, None, "Statistical", "MODE(number1, [number2], ...)", "Returns the most frequently occurring value.")
def MODE(*args):
    nums = list(_numbers(args))
    counts: dict[float, int] = {}
    for x in nums:
        counts[x] = counts.get(x, 0) + 1
    best = max(counts.values(), default=0)
    if best < 2:
        raise FormulaError(ERR_NA)
    return next(x for x in nums if counts[x] == best)


@fn("STDEV", 1, None, "Statistical", "STDEV(number1, [number2], ...)", "Estimates standard deviation based on a sample.")
def STDEV(*args):
    nums = list(_numbers(args))
    if len(nums) < 2:
        raise FormulaError(ERR_DIV0)
    return statistics.stdev(nums)


@fn("STDEVP", 1, None, "Statistical", "STDEVP(number1, [number2], ...)", "Calculates standard deviation based on the entire population.")
def STDEVP(*args):
    nums = list(_numbers(args))
    if not nums:
        raise FormulaError(ERR_DIV0)
    return statistics.pstdev(nums)


@fn("VAR", 1, None, "Statistical", "VAR(number1, [number2], ...)", "Estimates variance based on a sample.")
def VAR(*args):
    nums = list(_numbers(args))
    if len(nums) < 2:
        raise FormulaError(ERR_DIV0)
    return statistics.variance(nums)


@fn("COUNT", 1, None, "Statistical", "COUNT(value1, [value2], ...)", "Counts the number of cells that contain numbers.")
def COUNT(*args):
    n = 0
    for a in args:
        if isinstance(a, RangeValue):
            n += sum(1 for v in a.iter_values() if isinstance(v, (int, float)) and not isinstance(v, bool))
        elif isinstance(a, (int, float)) and not isinstance(a, bool):
            n += 1
        elif isinstance(a, (bool, str)) and a is not MISSING:
            n += 1 if (isinstance(a, bool) or parse_number_text(a) is not None) else 0
    return float(n)


@fn("COUNTA", 1, None, "Statistical", "COUNTA(value1, [value2], ...)", "Counts the number of cells that are not empty.")
def COUNTA(*args):
    return float(sum(1 for v in _all_values(args) if v is not None and v != "" or isinstance(v, ErrorValue)))


@fn("COUNTBLANK", 1, 1, "Statistical", "COUNTBLANK(range)", "Counts the number of empty cells in a range.")
def COUNTBLANK(rng):
    if not isinstance(rng, RangeValue):
        raise FormulaError(ERR_VALUE)
    filled = sum(1 for v in rng.iter_values() if v is not None and v != "")
    return float(rng.rows * rng.cols - filled)


@fn("COUNTIF", 2, 2, "Statistical", "COUNTIF(range, criteria)", "Counts the cells within a range that meet the given condition.")
def COUNTIF(rng, crit):
    if not isinstance(rng, RangeValue):
        raise FormulaError(ERR_VALUE)
    pred = make_criteria(crit)
    if pred(None):  # criteria matches blanks: must scan the whole range
        return float(sum(1 for i in range(rng.rows) for j in range(rng.cols) if pred(rng.get(i, j))))
    return float(sum(1 for v in rng.iter_values() if pred(v)))


@fn("COUNTIFS", 2, None, "Statistical", "COUNTIFS(criteria_range1, criteria1, ...)", "Counts the cells that meet multiple criteria.")
def COUNTIFS(*rc):
    if len(rc) % 2:
        raise FormulaError(ERR_VALUE)
    pairs = _pairs_for_ifs(list(rc))
    first = pairs[0][0]
    return float(sum(1 for _ in _matching_offsets(first.effective_rows(), first.cols, pairs)))


@fn("AVERAGEIF", 2, 3, "Statistical", "AVERAGEIF(range, criteria, [average_range])", "Averages the cells that meet a condition.")
def AVERAGEIF(rng, crit, avg_rng=MISSING):
    if not isinstance(rng, RangeValue):
        raise FormulaError(ERR_VALUE)
    target = rng if avg_rng is MISSING else avg_rng
    pred = make_criteria(crit)
    vals = [target.get(i, j) for i in range(rng.effective_rows()) for j in range(rng.cols) if pred(rng.get(i, j))]
    nums = [float(v) for v in vals if isinstance(v, (int, float)) and not isinstance(v, bool)]
    if not nums:
        raise FormulaError(ERR_DIV0)
    return math.fsum(nums) / len(nums)


@fn("AVERAGEIFS", 3, None, "Statistical", "AVERAGEIFS(average_range, criteria_range1, criteria1, ...)",
    "Averages the cells that meet multiple criteria.")
def AVERAGEIFS(avg_rng, *rc):
    if len(rc) % 2 or not isinstance(avg_rng, RangeValue):
        raise FormulaError(ERR_VALUE)
    pairs = _pairs_for_ifs(list(rc))
    nums = [float(v) for i, j in _matching_offsets(avg_rng.effective_rows(), avg_rng.cols, pairs)
            for v in [avg_rng.get(i, j)] if isinstance(v, (int, float)) and not isinstance(v, bool)]
    if not nums:
        raise FormulaError(ERR_DIV0)
    return math.fsum(nums) / len(nums)


def _kth(args, k, largest):
    nums = sorted(_numbers([args]), reverse=largest)
    k = _int(k)
    if k < 1 or k > len(nums):
        raise FormulaError(ERR_NUM)
    return nums[k - 1]


@fn("LARGE", 2, 2, "Statistical", "LARGE(array, k)", "Returns the k-th largest value in a data set.")
def LARGE(arr, k):
    return _kth(arr, k, True)


@fn("SMALL", 2, 2, "Statistical", "SMALL(array, k)", "Returns the k-th smallest value in a data set.")
def SMALL(arr, k):
    return _kth(arr, k, False)


@fn("RANK", 2, 3, "Statistical", "RANK(number, ref, [order])", "Returns the rank of a number in a list of numbers.")
def RANK(x, ref, order=MISSING):
    x = _num(x)
    nums = list(_numbers([ref]))
    if x not in nums:
        raise FormulaError(ERR_NA)
    asc = order is not MISSING and _num(order) != 0
    return float(1 + sum(1 for v in nums if (v < x if asc else v > x)))


# --------------------------------------------------------------------------- logical

@fn("IF", 1, 3, "Logical", "IF(logical_test, [value_if_true], [value_if_false])",
    "Returns one value if a condition is TRUE and another if it is FALSE.", lazy=True)
def IF(test, if_true=None, if_false=None):
    cond = _bool(test())
    branch = if_true if cond else if_false
    if branch is None:
        return cond
    v = branch()
    return 0.0 if v is MISSING else v


@fn("IFERROR", 2, 2, "Logical", "IFERROR(value, value_if_error)", "Returns value_if_error if the expression is an error.", lazy=True)
def IFERROR(value, alt):
    try:
        v = value()
        v = _scalar(v) if isinstance(v, RangeValue) else v
    except FormulaError:
        return alt()
    return alt() if is_error(v) else v


@fn("IFNA", 2, 2, "Logical", "IFNA(value, value_if_na)", "Returns value_if_na if the expression is #N/A.", lazy=True)
def IFNA(value, alt):
    try:
        v = value()
        v = _scalar(v) if isinstance(v, RangeValue) else v
    except FormulaError as exc:
        if exc.error is ERR_NA:
            return alt()
        raise
    return alt() if v is ERR_NA else v


@fn("IFS", 2, None, "Logical", "IFS(test1, value1, [test2, value2], ...)", "Returns the value for the first TRUE condition.", lazy=True)
def IFS(*pairs):
    if len(pairs) % 2:
        raise FormulaError(ERR_VALUE)
    for k in range(0, len(pairs), 2):
        if _bool(pairs[k]()):
            return pairs[k + 1]()
    raise FormulaError(ERR_NA)


@fn("SWITCH", 3, None, "Logical", "SWITCH(expression, value1, result1, ..., [default])",
    "Evaluates an expression against a list of values and returns the matching result.", lazy=True)
def SWITCH(expr, *rest):
    target = _scalar(expr())
    k = 0
    while k + 1 < len(rest):
        if compare(target, _scalar(rest[k]())) == 0:
            return rest[k + 1]()
        k += 2
    if k < len(rest):
        return rest[k]()
    raise FormulaError(ERR_NA)


def _logical_values(args):
    out = []
    for v in _all_values(args):
        if isinstance(v, ErrorValue):
            raise FormulaError(v)
        if v is None or (isinstance(v, str) and v.upper() not in ("TRUE", "FALSE")):
            continue
        out.append(to_bool(v))
    if not out:
        raise FormulaError(ERR_VALUE)
    return out


@fn("AND", 1, None, "Logical", "AND(logical1, [logical2], ...)", "Returns TRUE if all arguments are TRUE.")
def AND(*args):
    return all(_logical_values(args))


@fn("OR", 1, None, "Logical", "OR(logical1, [logical2], ...)", "Returns TRUE if any argument is TRUE.")
def OR(*args):
    return any(_logical_values(args))


@fn("XOR", 1, None, "Logical", "XOR(logical1, [logical2], ...)", "Returns TRUE if an odd number of arguments are TRUE.")
def XOR(*args):
    return sum(_logical_values(args)) % 2 == 1


@fn("NOT", 1, 1, "Logical", "NOT(logical)", "Reverses the logic of its argument.")
def NOT(x):
    return not _bool(x)


@fn("TRUE", 0, 0, "Logical", "TRUE()", "Returns the logical value TRUE.")
def TRUE_():
    return True


@fn("FALSE", 0, 0, "Logical", "FALSE()", "Returns the logical value FALSE.")
def FALSE_():
    return False


# --------------------------------------------------------------------------- information

@fn("ISBLANK", 1, 1, "Information", "ISBLANK(value)", "Returns TRUE if the value is blank.")
def ISBLANK(v):
    return _scalar(v) is None


@fn("ISNUMBER", 1, 1, "Information", "ISNUMBER(value)", "Returns TRUE if the value is a number.")
def ISNUMBER(v):
    v = _scalar(v)
    return isinstance(v, (int, float)) and not isinstance(v, bool)


@fn("ISTEXT", 1, 1, "Information", "ISTEXT(value)", "Returns TRUE if the value is text.")
def ISTEXT(v):
    return isinstance(_scalar(v), str)


@fn("ISLOGICAL", 1, 1, "Information", "ISLOGICAL(value)", "Returns TRUE if the value is a logical value.")
def ISLOGICAL(v):
    return isinstance(_scalar(v), bool)


@fn("ISERROR", 1, 1, "Information", "ISERROR(value)", "Returns TRUE if the value is any error value.", lazy=True)
def ISERROR(v):
    try:
        return is_error(_scalar(v()))
    except FormulaError:
        return True


@fn("ISNA", 1, 1, "Information", "ISNA(value)", "Returns TRUE if the value is the #N/A error.", lazy=True)
def ISNA(v):
    try:
        return _scalar(v()) is ERR_NA
    except FormulaError as exc:
        return exc.error is ERR_NA


@fn("ISEVEN", 1, 1, "Information", "ISEVEN(number)", "Returns TRUE if the number is even.")
def ISEVEN(x):
    return int(_num(x)) % 2 == 0


@fn("ISODD", 1, 1, "Information", "ISODD(number)", "Returns TRUE if the number is odd.")
def ISODD(x):
    return int(_num(x)) % 2 == 1


@fn("NA", 0, 0, "Information", "NA()", "Returns the error value #N/A.")
def NA():
    return ERR_NA


@fn("N", 1, 1, "Information", "N(value)", "Converts a value to a number.")
def N(v):
    v = _scalar(v)
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, ErrorValue):
        return v
    return 0.0


# --------------------------------------------------------------------------- text

@fn("CONCATENATE", 1, None, "Text", "CONCATENATE(text1, [text2], ...)", "Joins several text items into one.")
def CONCATENATE(*args):
    return "".join(_txt(a) for a in args)


@fn("CONCAT", 1, None, "Text", "CONCAT(text1, [text2], ...)", "Joins text from multiple ranges and/or strings.")
def CONCAT(*args):
    return "".join(to_text(v) for v in _all_values_dense(args))


def _all_values_dense(args):
    for a in args:
        if isinstance(a, RangeValue):
            for i in range(a.effective_rows()):
                for j in range(a.effective_cols()):
                    yield a.get(i, j)
        elif a is not MISSING:
            yield a


@fn("TEXTJOIN", 3, None, "Text", "TEXTJOIN(delimiter, ignore_empty, text1, ...)", "Joins text using a delimiter.")
def TEXTJOIN(delim, ignore_empty, *args):
    d, ign = _txt(delim), _bool(ignore_empty)
    parts = [to_text(v) for v in _all_values_dense(args)]
    if ign:
        parts = [p for p in parts if p != ""]
    return d.join(parts)


@fn("LEN", 1, 1, "Text", "LEN(text)", "Returns the number of characters in a text string.")
def LEN(t):
    return float(len(_txt(t)))


@fn("LEFT", 1, 2, "Text", "LEFT(text, [num_chars])", "Returns the leftmost characters from a text value.")
def LEFT(t, n=MISSING):
    k = 1 if n is MISSING else _int(n)
    if k < 0:
        raise FormulaError(ERR_VALUE)
    return _txt(t)[:k]


@fn("RIGHT", 1, 2, "Text", "RIGHT(text, [num_chars])", "Returns the rightmost characters from a text value.")
def RIGHT(t, n=MISSING):
    k = 1 if n is MISSING else _int(n)
    if k < 0:
        raise FormulaError(ERR_VALUE)
    s = _txt(t)
    return s[len(s) - k:] if k else ""


@fn("MID", 3, 3, "Text", "MID(text, start_num, num_chars)", "Returns characters from the middle of a text string.")
def MID(t, start, n):
    s, k = _int(start), _int(n)
    if s < 1 or k < 0:
        raise FormulaError(ERR_VALUE)
    return _txt(t)[s - 1:s - 1 + k]


@fn("UPPER", 1, 1, "Text", "UPPER(text)", "Converts text to uppercase.")
def UPPER(t):
    return _txt(t).upper()


@fn("LOWER", 1, 1, "Text", "LOWER(text)", "Converts text to lowercase.")
def LOWER(t):
    return _txt(t).lower()


@fn("PROPER", 1, 1, "Text", "PROPER(text)", "Capitalizes the first letter in each word of a text value.")
def PROPER(t):
    return re.sub(r"[A-Za-z]+", lambda m: m.group(0)[0].upper() + m.group(0)[1:].lower(), _txt(t))


@fn("TRIM", 1, 1, "Text", "TRIM(text)", "Removes extra spaces from text.")
def TRIM(t):
    return re.sub(r" +", " ", _txt(t)).strip(" ")


@fn("SUBSTITUTE", 3, 4, "Text", "SUBSTITUTE(text, old_text, new_text, [instance_num])", "Substitutes new text for old text.")
def SUBSTITUTE(t, old, new, inst=MISSING):
    s, o, nw = _txt(t), _txt(old), _txt(new)
    if not o:
        return s
    if inst is MISSING:
        return s.replace(o, nw)
    k = _int(inst)
    if k < 1:
        raise FormulaError(ERR_VALUE)
    idx = -1
    for _ in range(k):
        idx = s.find(o, idx + 1)
        if idx < 0:
            return s
    return s[:idx] + nw + s[idx + len(o):]


@fn("REPLACE", 4, 4, "Text", "REPLACE(old_text, start_num, num_chars, new_text)", "Replaces characters within text.")
def REPLACE(t, start, n, new):
    s, st, k = _txt(t), _int(start), _int(n)
    if st < 1 or k < 0:
        raise FormulaError(ERR_VALUE)
    return s[:st - 1] + _txt(new) + s[st - 1 + k:]


@fn("FIND", 2, 3, "Text", "FIND(find_text, within_text, [start_num])", "Finds one text value within another (case-sensitive).")
def FIND(needle, hay, start=MISSING):
    st = 1 if start is MISSING else _int(start)
    s = _txt(hay)
    if st < 1 or st > len(s) + 1:
        raise FormulaError(ERR_VALUE)
    idx = s.find(_txt(needle), st - 1)
    if idx < 0:
        raise FormulaError(ERR_VALUE)
    return float(idx + 1)


@fn("SEARCH", 2, 3, "Text", "SEARCH(find_text, within_text, [start_num])", "Finds one text value within another (not case-sensitive, wildcards allowed).")
def SEARCH(needle, hay, start=MISSING):
    st = 1 if start is MISSING else _int(start)
    s = _txt(hay)
    if st < 1 or st > len(s) + 1:
        raise FormulaError(ERR_VALUE)
    pat = _wildcard_regex(_txt(needle)).pattern[1:-1]
    m = re.compile(pat, re.IGNORECASE | re.DOTALL).search(s, st - 1)
    if not m:
        raise FormulaError(ERR_VALUE)
    return float(m.start() + 1)


@fn("REPT", 2, 2, "Text", "REPT(text, number_times)", "Repeats text a given number of times.")
def REPT(t, n):
    k = _int(n)
    if k < 0:
        raise FormulaError(ERR_VALUE)
    return _txt(t) * k


@fn("EXACT", 2, 2, "Text", "EXACT(text1, text2)", "Checks whether two text values are exactly the same.")
def EXACT(a, b):
    return _txt(a) == _txt(b)


@fn("VALUE", 1, 1, "Text", "VALUE(text)", "Converts a text argument to a number.")
def VALUE(t):
    v = _scalar(t)
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    return to_number(to_text(v))


@fn("TEXT", 2, 2, "Text", "TEXT(value, format_text)", "Formats a number and converts it to text.")
def TEXT(v, fmt):
    from tabrix.engine.numfmt import format_value  # local import avoids a cycle
    val = _scalar(v)
    if isinstance(val, str):
        n = parse_number_text(val)
        val = n if n is not None else val
    return format_value(val, _txt(fmt)).text


@fn("CHAR", 1, 1, "Text", "CHAR(number)", "Returns the character specified by the code number.")
def CHAR(n):
    k = _int(n)
    if not 1 <= k <= 255:
        raise FormulaError(ERR_VALUE)
    return bytes([k]).decode("cp1252", errors="replace")


@fn("CODE", 1, 1, "Text", "CODE(text)", "Returns a numeric code for the first character in a text string.")
def CODE(t):
    s = _txt(t)
    if not s:
        raise FormulaError(ERR_VALUE)
    try:
        return float(s[0].encode("cp1252")[0])
    except UnicodeEncodeError:
        return float(ord(s[0]))


# --------------------------------------------------------------------------- date & time

def _today_serial() -> float:
    return date_to_serial(_dt.date.today())


@fn("TODAY", 0, 0, "Date & Time", "TODAY()", "Returns the serial number of today's date.", volatile=True)
def TODAY():
    return _today_serial()


@fn("NOW", 0, 0, "Date & Time", "NOW()", "Returns the serial number of the current date and time.", volatile=True)
def NOW():
    return date_to_serial(_dt.datetime.now())


@fn("DATE", 3, 3, "Date & Time", "DATE(year, month, day)", "Returns the serial number of a particular date.")
def DATE(y, m, d):
    y, m, d = _int(y), _int(m), _int(d)
    if 0 <= y < 1900:
        y += 1900
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    try:
        base = _dt.date(y, m, 1)
    except ValueError:
        raise FormulaError(ERR_NUM)
    serial = date_to_serial(base) + (d - 1)
    if serial < 0:
        raise FormulaError(ERR_NUM)
    return serial


@fn("TIME", 3, 3, "Date & Time", "TIME(hour, minute, second)", "Returns the serial number of a particular time.")
def TIME(h, m, s):
    total = _int(h) * 3600 + _int(m) * 60 + _int(s)
    if total < 0:
        raise FormulaError(ERR_NUM)
    return (total % 86400) / 86400


def _dt_of(v) -> _dt.datetime:
    return serial_to_datetime(_num(v))


@fn("YEAR", 1, 1, "Date & Time", "YEAR(serial_number)", "Returns the year of a date.")
def YEAR(v):
    return float(_dt_of(v).year)


@fn("MONTH", 1, 1, "Date & Time", "MONTH(serial_number)", "Returns the month of a date (1-12).")
def MONTH(v):
    return float(_dt_of(v).month)


@fn("DAY", 1, 1, "Date & Time", "DAY(serial_number)", "Returns the day of the month (1-31).")
def DAY(v):
    return float(_dt_of(v).day)


@fn("HOUR", 1, 1, "Date & Time", "HOUR(serial_number)", "Returns the hour of a time value (0-23).")
def HOUR(v):
    return float(_dt_of(v).hour)


@fn("MINUTE", 1, 1, "Date & Time", "MINUTE(serial_number)", "Returns the minute of a time value (0-59).")
def MINUTE(v):
    return float(_dt_of(v).minute)


@fn("SECOND", 1, 1, "Date & Time", "SECOND(serial_number)", "Returns the second of a time value (0-59).")
def SECOND(v):
    return float(_dt_of(v).second)


@fn("WEEKDAY", 1, 2, "Date & Time", "WEEKDAY(serial_number, [return_type])", "Returns the day of the week (1 = Sunday by default).")
def WEEKDAY(v, rt=MISSING):
    wd = _dt_of(v).weekday()  # Monday = 0
    kind = 1 if rt is MISSING else _int(rt)
    if kind == 1:
        return float((wd + 1) % 7 + 1)
    if kind == 2:
        return float(wd + 1)
    if kind == 3:
        return float(wd)
    raise FormulaError(ERR_NUM)


@fn("EDATE", 2, 2, "Date & Time", "EDATE(start_date, months)", "Returns the date that is a number of months before or after a date.")
def EDATE(start, months):
    d = _dt_of(start).date()
    m0 = d.month - 1 + _int(months)
    y, m = d.year + m0 // 12, m0 % 12 + 1
    import calendar
    day = min(d.day, calendar.monthrange(y, m)[1])
    return date_to_serial(_dt.date(y, m, day))


@fn("EOMONTH", 2, 2, "Date & Time", "EOMONTH(start_date, months)", "Returns the last day of the month before or after a number of months.")
def EOMONTH(start, months):
    import calendar
    d = _dt_of(start).date()
    m0 = d.month - 1 + _int(months)
    y, m = d.year + m0 // 12, m0 % 12 + 1
    return date_to_serial(_dt.date(y, m, calendar.monthrange(y, m)[1]))


@fn("DAYS", 2, 2, "Date & Time", "DAYS(end_date, start_date)", "Returns the number of days between two dates.")
def DAYS(end, start):
    return float(math.floor(_num(end)) - math.floor(_num(start)))


@fn("DATEDIF", 3, 3, "Date & Time", "DATEDIF(start_date, end_date, unit)", "Calculates the number of days, months or years between two dates.")
def DATEDIF(start, end, unit):
    a, b, u = _dt_of(start).date(), _dt_of(end).date(), _txt(unit).upper()
    if a > b:
        raise FormulaError(ERR_NUM)
    months = (b.year - a.year) * 12 + (b.month - a.month) - (1 if b.day < a.day else 0)
    if u == "D":
        return float((b - a).days)
    if u == "M":
        return float(months)
    if u == "Y":
        return float(months // 12)
    if u == "YM":
        return float(months % 12)
    if u == "MD":
        return float(b.day - a.day if b.day >= a.day else (b - _dt.date(b.year if b.month > 1 else b.year - 1,
                                                                         b.month - 1 if b.month > 1 else 12, 1)).days - a.day + 1)
    raise FormulaError(ERR_NUM)


# --------------------------------------------------------------------------- lookup & reference

def _match_index(lookup: Any, values: list[Any], mode: int) -> int:
    """Return 0-based index or raise #N/A. mode: 0 exact, 1 <= (sorted asc), -1 >= (sorted desc)."""
    lookup = _scalar(lookup)
    if mode == 0:
        if isinstance(lookup, str) and any(ch in lookup for ch in "*?"):
            rx = _wildcard_regex(lookup)
            for i, v in enumerate(values):
                if isinstance(v, str) and rx.match(v):
                    return i
        else:
            for i, v in enumerate(values):
                if v is None or isinstance(v, ErrorValue):
                    continue
                if type(v) is bool and type(lookup) is not bool or type(lookup) is bool and type(v) is not bool:
                    continue
                if (isinstance(v, str)) != (isinstance(lookup, str)):
                    continue
                if compare(v, lookup) == 0:
                    return i
        raise FormulaError(ERR_NA)
    best = -1
    for i, v in enumerate(values):
        if v is None or isinstance(v, ErrorValue) or isinstance(v, str) != isinstance(lookup, str):
            continue
        c = compare(v, lookup)
        if c == 0:
            return i
        if (mode == 1 and c < 0) or (mode == -1 and c > 0):
            best = i
        else:
            break
    if best < 0:
        raise FormulaError(ERR_NA)
    return best


@fn("VLOOKUP", 3, 4, "Lookup & Reference", "VLOOKUP(lookup_value, table_array, col_index_num, [range_lookup])",
    "Looks in the first column of a table and returns a value in the same row from another column.")
def VLOOKUP(lookup, table, col, approx=MISSING):
    if not isinstance(table, RangeValue):
        raise FormulaError(ERR_VALUE)
    k = _int(col)
    if k < 1:
        raise FormulaError(ERR_VALUE)
    if k > table.cols:
        raise FormulaError(ERR_REF)
    exact = approx is not MISSING and not _bool(approx)
    i = _match_index(lookup, table.column(0), 0 if exact else 1)
    return table.get(i, k - 1)


@fn("HLOOKUP", 3, 4, "Lookup & Reference", "HLOOKUP(lookup_value, table_array, row_index_num, [range_lookup])",
    "Looks in the top row of a table and returns a value in the same column from another row.")
def HLOOKUP(lookup, table, row, approx=MISSING):
    if not isinstance(table, RangeValue):
        raise FormulaError(ERR_VALUE)
    k = _int(row)
    if k < 1:
        raise FormulaError(ERR_VALUE)
    if k > table.rows:
        raise FormulaError(ERR_REF)
    exact = approx is not MISSING and not _bool(approx)
    j = _match_index(lookup, table.row(0), 0 if exact else 1)
    return table.get(k - 1, j)


def _vector(rv: Any) -> list[Any]:
    if isinstance(rv, RangeValue):
        if rv.cols == 1:
            return rv.column(0)
        if rv.rows == 1:
            return rv.row(0)
        raise FormulaError(ERR_NA)
    return [_scalar(rv)]


@fn("MATCH", 2, 3, "Lookup & Reference", "MATCH(lookup_value, lookup_array, [match_type])",
    "Returns the relative position of an item in a range.")
def MATCH(lookup, arr, mt=MISSING):
    mode = 1 if mt is MISSING else int(_num(mt))
    mode = max(-1, min(1, mode))
    return float(_match_index(lookup, _vector(arr), mode) + 1)


@fn("INDEX", 2, 3, "Lookup & Reference", "INDEX(array, row_num, [column_num])", "Returns a value from a range by row and column number.")
def INDEX(arr, r, c=MISSING):
    if not isinstance(arr, RangeValue):
        if _int(r) in (0, 1) and (c is MISSING or _int(c) in (0, 1)):
            return _scalar(arr)
        raise FormulaError(ERR_REF)
    ri = _int(r)
    ci = 1 if c is MISSING else _int(c)
    if c is MISSING and arr.rows == 1:
        ri, ci = 1, ri
    if ri < 1 or ci < 1 or ri > arr.rows or ci > arr.cols:
        raise FormulaError(ERR_REF)
    return arr.get(ri - 1, ci - 1)


@fn("XLOOKUP", 3, 5, "Lookup & Reference", "XLOOKUP(lookup_value, lookup_array, return_array, [if_not_found], [match_mode])",
    "Searches a range for a match and returns the corresponding item from a second range.")
def XLOOKUP(lookup, look_arr, ret_arr, if_not_found=MISSING, match_mode=MISSING):
    keys = _vector(look_arr)
    mm = 0 if match_mode is MISSING else _int(match_mode)
    try:
        if mm == 0:
            i = _match_index(lookup, keys, 0)
        elif mm in (-1, 1):
            target = _scalar(lookup)
            cands = [(k, v) for k, v in enumerate(keys) if isinstance(v, (int, float)) and not isinstance(v, bool)
                     or isinstance(v, str) and isinstance(target, str)]
            exact = [k for k, v in cands if compare(v, target) == 0]
            if exact:
                i = exact[0]
            else:
                if mm == -1:
                    smaller = [(v, k) for k, v in cands if compare(v, target) < 0]
                    if not smaller:
                        raise FormulaError(ERR_NA)
                    i = max(smaller, key=lambda t: (t[0], -t[1]))[1]
                else:
                    larger = [(v, k) for k, v in cands if compare(v, target) > 0]
                    if not larger:
                        raise FormulaError(ERR_NA)
                    i = min(larger, key=lambda t: (t[0], t[1]))[1]
        elif mm == 2:
            i = _match_index(lookup, keys, 0)
        else:
            raise FormulaError(ERR_VALUE)
    except FormulaError as exc:
        if exc.error is ERR_NA and if_not_found is not MISSING:
            return _scalar(if_not_found)
        raise
    if isinstance(ret_arr, RangeValue):
        if ret_arr.cols == 1 or (isinstance(look_arr, RangeValue) and look_arr.cols == 1):
            return ret_arr.get(i, 0)
        return ret_arr.get(0, i)
    return _scalar(ret_arr)


@fn("CHOOSE", 2, None, "Lookup & Reference", "CHOOSE(index_num, value1, [value2], ...)", "Chooses a value from a list of values.", lazy=True)
def CHOOSE(idx, *options):
    k = _int(idx())
    if k < 1 or k > len(options):
        raise FormulaError(ERR_VALUE)
    return options[k - 1]()


@fn("ROWS", 1, 1, "Lookup & Reference", "ROWS(array)", "Returns the number of rows in a reference.")
def ROWS(a):
    return float(a.rows if isinstance(a, RangeValue) else 1)


@fn("COLUMNS", 1, 1, "Lookup & Reference", "COLUMNS(array)", "Returns the number of columns in a reference.")
def COLUMNS(a):
    return float(a.cols if isinstance(a, RangeValue) else 1)


def function_names() -> list[str]:
    return sorted(REGISTRY)


def categories() -> dict[str, list[FunctionSpec]]:
    out: dict[str, list[FunctionSpec]] = {}
    for spec in sorted(REGISTRY.values(), key=lambda s: s.name):
        out.setdefault(spec.category, []).append(spec)
    return out
