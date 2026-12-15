import pytest

from tabrix.engine.formula.values import date_to_serial
from tabrix.engine.numfmt import format_value, is_date_format, parse_input


@pytest.mark.parametrize("value,fmt,expected", [
    (1234.567, "#,##0.00", "1,234.57"), (-1234.5, "#,##0.00", "-1,234.50"), (0.256, "0.0%", "25.6%"),
    (1234.5, "$#,##0.00", "$1,234.50"), (12345678, "0.00E+00", "1.23E+07"), (1.75, "# ?/?", "1 3/4"),
    (3, "0000", "0003"), (0.1 + 0.2, "General", "0.3"), (1e20, "General", "1E+20"), (True, "General", "TRUE"),
    ("text", "General", "text"), (5, '0" units"', "5 units"),
])
def test_number_formats(value, fmt, expected):
    assert format_value(value, fmt).text == expected


def test_section_colour():
    out = format_value(-5, "$#,##0.00;[Red]-$#,##0.00")
    assert out.text == "-$5.00" and out.color == "#FF0000"


def test_dates():
    import datetime as d
    x = date_to_serial(d.datetime(2024, 3, 5, 14, 7, 9))
    assert format_value(x, "yyyy-mm-dd").text == "2024-03-05"
    assert format_value(x, "dddd, mmmm d, yyyy").text == "Tuesday, March 5, 2024"
    assert format_value(x, "h:mm:ss AM/PM").text == "2:07:09 PM"
    assert format_value(x, "mm:ss").text == "07:09"
    assert is_date_format("m/d/yyyy") and not is_date_format("#,##0.00") and not is_date_format("0%")
    assert date_to_serial(d.date(1900, 3, 1)) == 61
    assert date_to_serial(d.date(2024, 1, 1)) == 45292


@pytest.mark.parametrize("text,kind,value,fmt", [
    ("42", "number", 42.0, None), ("1,234.50", "number", 1234.5, "#,##0.00"), ("15%", "number", 0.15, "0%"),
    ("$1,200.5", "number", 1200.5, "$#,##0.00"), ("2024-03-05", "number", 45356.0, "yyyy-mm-dd"),
    ("TRUE", "bool", True, None), ("'0012", "text", "0012", None), ("hello", "text", "hello", None),
])
def test_parse_input(text, kind, value, fmt):
    p = parse_input(text)
    assert (p.kind, p.value, p.number_format) == (kind, value, fmt)


@pytest.mark.parametrize("fmt,delta,sample,expected", [
    ("General", 1, 3.14, "0.000"), ("General", -1, 3.14, "0.0"), ("General", 1, 5, "0.0"),
    ("0.00", 1, None, "0.000"), ("0.00", -1, None, "0.0"), ("0.0", -1, None, "0"), ("0", 1, None, "0.0"),
    ("#,##0", 1, None, "#,##0.0"), ("0%", 1, None, "0.0%"), ("$#,##0.00", -1, None, "$#,##0.0"),
    ("#,##0.00;[Red]-#,##0.00", -1, None, "#,##0.0;[Red]-#,##0.0"), ("yyyy-mm-dd", 1, None, "yyyy-mm-dd"),
])
def test_adjust_decimals(fmt, delta, sample, expected):
    from tabrix.engine.numfmt import adjust_decimals
    assert adjust_decimals(fmt, delta, sample) == expected
