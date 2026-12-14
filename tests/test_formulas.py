import math

import pytest

from tabrix.engine import Workbook
from tabrix.engine.formula.values import ERR_DIV0, ERR_NA, ERR_NAME, ERR_REF, ERR_VALUE


@pytest.fixture
def wb():
    w = Workbook(["Sheet1", "Data"])
    s = w.sheets[0]
    with w.batch():
        for i, v in enumerate([10, 20, 30, 40]):
            w.set_value(s, i, 0, float(v))           # A1:A4
        for i, v in enumerate(["apple", "banana", "apple", "cherry"]):
            w.set_value(s, i, 1, v)                  # B1:B4
    return w


def calc(w, formula, sheet=0):
    s = w.sheets[sheet]
    w.set_formula(s, 99, 25, formula)
    return s.value(99, 25)


@pytest.mark.parametrize("formula,expected", [
    ("=1+2*3", 7), ("=(1+2)*3", 9), ("=-2^2", 4), ("=2^3^2", 64), ("=10%", 0.1), ("=5&\"x\"", "5x"),
    ("=1=1", True), ("=\"a\"<\"B\"", True), ("=SUM(A1:A4)", 100), ("=AVERAGE(A1:A4)", 25),
    ("=MAX(A:A)", 40), ("=MIN(A1:A4,5)", 5), ("=COUNT(A1:B4)", 4), ("=COUNTA(A1:B4)", 8),
    ("=COUNTIF(B1:B4,\"apple\")", 2), ("=COUNTIF(A1:A4,\">15\")", 3), ("=SUMIF(B1:B4,\"apple\",A1:A4)", 40),
    ("=SUMIFS(A1:A4,B1:B4,\"a*\",A1:A4,\">10\")", 30), ("=IF(A1>5,\"big\",\"small\")", "big"),
    ("=IFERROR(1/0,\"oops\")", "oops"), ("=VLOOKUP(30,A1:B4,2,FALSE)", "apple"),
    ("=INDEX(B1:B4,MATCH(40,A1:A4,0))", "cherry"), ("=XLOOKUP(\"cherry\",B1:B4,A1:A4)", 40),
    ("=ROUND(2.345,2)", 2.35), ("=ROUND(-2.5,0)", -3), ("=MOD(-3,2)", 1), ("=LEN(\"hello\")", 5),
    ("=UPPER(LEFT(B2,3))", "BAN"), ("=TEXT(0.256,\"0.0%\")", "25.6%"), ("=CONCAT(\"a\",B1)", "aapple"),
    ("=TEXTJOIN(\"-\",TRUE,B1:B3)", "apple-banana-apple"), ("=DATE(2024,1,31)+1", 45323),
    ("=YEAR(DATE(2024,2,29))", 2024), ("=AND(TRUE,A1>5)", True), ("=SUBSTITUTE(\"a-b-c\",\"-\",\"+\",2)", "a-b+c"),
    ("=SUMPRODUCT(A1:A2,A3:A4)", 10 * 30 + 20 * 40), ("=Data!A1+1", 1), ("=IF(1,,2)", 0),
    ("=TRIM(\"  a   b  \")", "a b"), ("=PROPER(\"hello WORLD\")", "Hello World"),
])
def test_formula_values(wb, formula, expected):
    assert calc(wb, formula) == pytest.approx(expected) if isinstance(expected, (int, float)) and not isinstance(expected, bool) \
        else calc(wb, formula) == expected


@pytest.mark.parametrize("formula,err", [
    ("=1/0", ERR_DIV0), ("=\"a\"+1", ERR_VALUE), ("=NOSUCHFN(1)", ERR_NAME), ("=Missing!A1", ERR_REF),
    ("=VLOOKUP(99,A1:B4,2,FALSE)", ERR_NA), ("=foo", ERR_NAME), ("=SUM(", ERR_NAME),
])
def test_errors(wb, formula, err):
    assert calc(wb, formula) is err


def test_dependents_recalculate(wb):
    s = wb.sheets[0]
    wb.set_formula(s, 0, 2, "=A1*2")      # C1
    wb.set_formula(s, 1, 2, "=C1+SUM(A1:A4)")  # C2
    assert s.value(1, 2) == 120
    wb.set_value(s, 0, 0, 100.0)
    assert s.value(0, 2) == 200
    assert s.value(1, 2) == 200 + 190


def test_long_chain_no_recursion_limit():
    w = Workbook()
    s = w.sheets[0]
    with w.batch():
        w.set_value(s, 0, 0, 1.0)
        for r in range(1, 5000):
            w.set_formula(s, r, 0, f"=A{r}+1")
    assert s.value(4999, 0) == 5000
    w.set_value(s, 0, 0, 10.0)
    assert s.value(4999, 0) == 5009


def test_circular_reference_detected():
    w = Workbook()
    s = w.sheets[0]
    w.set_formula(s, 0, 0, "=B1+1")
    w.set_formula(s, 0, 1, "=A1+1")
    assert s.value(0, 0) == 0 and s.value(0, 1) == 0
    assert len(w.circular_cells) == 2
    w.set_value(s, 0, 1, 5.0)
    assert s.value(0, 0) == 6
    assert not w.circular_cells


def test_cross_sheet_and_rename(wb):
    data = wb.sheets[1]
    wb.set_value(data, 0, 0, 7.0)
    assert calc(wb, "=Data!A1*2") == 14
    wb.set_value(data, 0, 0, 8.0)
    assert wb.sheets[0].value(99, 25) == 16


def test_sheet_name_validation():
    w = Workbook()
    assert w.validate_sheet_name("ok name") is None
    assert w.validate_sheet_name("bad/name")
    assert w.validate_sheet_name("x" * 32)
    w.add_sheet("Second")
    with pytest.raises(Exception):
        w.add_sheet("second")
