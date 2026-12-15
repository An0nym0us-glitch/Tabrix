"""Number formatting with Excel-compatible format codes, and cell-input parsing.

Format codes are stored exactly as Excel stores them (e.g. ``#,##0.00``,
``0%``, ``yyyy-mm-dd``, ``$#,##0.00;[Red]-$#,##0.00``) so they round-trip
through XLSX files unchanged.

Supported: sections (``pos;neg;zero;text``), ``0 # ?`` digit placeholders,
thousands separators and scaling commas, decimals, percent, scientific
notation, quoted literals, backslash escapes, ``_x`` spacing, ``*x`` fill
(rendered as nothing), ``[Red]``-style colours, simple conditions
(``[<0]``), currency locale tags (``[$€-407]``), ``@`` text placeholders and
date/time codes (``y m d h s AM/PM``, elapsed ``[h]``).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Optional

from .formula.values import ErrorValue, format_general_number, parse_date_text, serial_to_datetime

_COLORS = {"black": "#000000", "blue": "#0000FF", "cyan": "#00FFFF", "green": "#008000", "magenta": "#FF00FF",
           "red": "#FF0000", "white": "#FFFFFF", "yellow": "#FFFF00"}

_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December"]
_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

# Common built-in formats offered in the UI.
PRESETS: dict[str, str] = {
    "General": "General",
    "Number": "#,##0.00",
    "Currency": "$#,##0.00",
    "Accounting": '_($* #,##0.00_);_($* (#,##0.00);_($* "-"??_);_(@_)',
    "Short Date": "m/d/yyyy",
    "Long Date": "dddd, mmmm d, yyyy",
    "ISO Date": "yyyy-mm-dd",
    "Time": "h:mm:ss AM/PM",
    "Percentage": "0.00%",
    "Fraction": "# ?/?",
    "Scientific": "0.00E+00",
    "Text": "@",
}


@dataclass(frozen=True)
class Formatted:
    text: str
    color: Optional[str] = None
    is_number: bool = False  # numbers are right-aligned under "general" alignment


# --------------------------------------------------------------------------- section parsing

def _split_sections(fmt: str) -> list[str]:
    sections, buf, i, in_q = [], [], 0, False
    while i < len(fmt):
        ch = fmt[i]
        if ch == '"':
            in_q = not in_q
        elif ch == "\\" and not in_q and i + 1 < len(fmt):
            buf.append(fmt[i:i + 2])
            i += 2
            continue
        elif ch == ";" and not in_q:
            sections.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    sections.append("".join(buf))
    return sections


_BRACKET = re.compile(r"\[([^\]]*)\]")
_COND = re.compile(r"^(<=|>=|<>|<|>|=)\s*(-?[0-9.]+)$")


@dataclass
class _Section:
    body: str
    color: Optional[str] = None
    cond: Optional[tuple[str, float]] = None
    elapsed: bool = False


def _parse_section(sec: str) -> _Section:
    color = None
    cond = None
    elapsed = False

    def repl(m: re.Match) -> str:
        nonlocal color, cond, elapsed
        tag = m.group(1)
        low = tag.lower()
        if low in _COLORS:
            color = _COLORS[low]
            return ""
        if low.startswith("color"):
            return ""
        cm = _COND.match(tag)
        if cm:
            cond = (cm.group(1), float(cm.group(2)))
            return ""
        if tag.startswith("$"):
            sym = tag[1:].split("-", 1)[0]
            return '"' + sym.replace('"', '') + '"'
        if low in ("h", "hh", "m", "mm", "s", "ss"):
            elapsed = True
            return "[" + tag + "]"
        return ""
    body = _BRACKET.sub(repl, sec)
    return _Section(body, color, cond, elapsed)


def _is_date_format(body: str) -> bool:
    stripped = re.sub(r'"[^"]*"|\\.|_.|\*.', "", body)
    stripped = re.sub(r"(?i)am/pm|a/p", "", stripped)
    if re.search(r"[#?]", stripped):
        return False
    if "0" in re.sub(r"(?i)s\.0+", "s", stripped):
        return False
    return bool(re.search(r"[ydhsmYDHSM]", stripped))


def _cond_ok(cond: tuple[str, float], x: float) -> bool:
    op, v = cond
    return {"<": x < v, ">": x > v, "=": x == v, "<=": x <= v, ">=": x >= v, "<>": x != v}[op]


def _choose_section(sections: list[_Section], x: float) -> tuple[_Section, bool]:
    """Return (section, use_abs). use_abs: the minus sign is supplied by the format."""
    if any(s.cond for s in sections[:2]):
        for i, s in enumerate(sections[:3]):
            if s.cond is None or _cond_ok(s.cond, x):
                return s, i > 0 and s.cond is not None or (i > 0 and x < 0)
        return sections[-1], False
    if x > 0 or len(sections) == 1:
        return sections[0], False
    if x < 0:
        return sections[1], True
    return (sections[2] if len(sections) >= 3 and sections[2].body != "" else sections[0]), False


# --------------------------------------------------------------------------- number rendering

def _literal_and_tokens(body: str) -> list[tuple[str, str]]:
    """Split a section into ('lit', text) and ('code', char) tokens."""
    out: list[tuple[str, str]] = []
    i = 0
    while i < len(body):
        ch = body[i]
        if ch == '"':
            j = body.find('"', i + 1)
            j = len(body) if j < 0 else j
            out.append(("lit", body[i + 1:j]))
            i = j + 1
        elif ch == "\\" and i + 1 < len(body):
            out.append(("lit", body[i + 1]))
            i += 2
        elif ch == "_" and i + 1 < len(body):
            out.append(("lit", " "))
            i += 2
        elif ch == "*" and i + 1 < len(body):
            i += 2  # fill character: not rendered in a fixed-width string
        elif ch in "$-+/():!^&'~{}<>= ,%.0#?eE@":
            out.append(("code", ch))
            i += 1
        else:
            out.append(("lit", ch))
            i += 1
    return out


def _group_thousands(digits: str) -> str:
    out = []
    for i, d in enumerate(reversed(digits)):
        if i and i % 3 == 0:
            out.append(",")
        out.append(d)
    return "".join(reversed(out))


def _format_number_body(x: float, body: str) -> str:
    toks = _literal_and_tokens(body)
    codes = "".join(t for k, t in toks if k == "code")
    if "@" in codes and not re.search(r"[0#?]", codes):
        return "".join(format_general_number(x) if (k == "code" and t == "@") else t for k, t in toks)
    if not re.search(r"[0#?]", codes):
        # e.g. a section made only of literals like "-" or "General"
        text = "".join(t for _, t in toks)
        if text.strip().lower() == "general":
            return format_general_number(x)
        return text

    percent = codes.count("%")
    x = x * (100 ** percent)

    # locate the numeric pattern (from first placeholder to last placeholder incl. , . E)
    idxs = [i for i, (k, t) in enumerate(toks) if k == "code" and t in "0#?"]
    start, end = idxs[0], idxs[-1]
    # extend to include exponent part like E+00
    sci_pos = None
    for i in range(start, len(toks)):
        k, t = toks[i]
        if k == "code" and t in "eE" and i + 1 < len(toks) and toks[i + 1][1] in "+-":
            sci_pos = i
            j = i + 2
            while j < len(toks) and toks[j][0] == "code" and toks[j][1] in "0#?":
                j += 1
            end = max(end, j - 1)
            break
    pattern_toks = toks[start:end + 1]
    prefix = "".join(t for k, t in toks[:start] if not (k == "code" and t == ","))
    suffix = "".join(t for k, t in toks[end + 1:] if not (k == "code" and t == ","))
    # trailing commas directly after the number scale by 1000
    scale_commas = 0
    j = end + 1
    while j < len(toks) and toks[j] == ("code", ","):
        scale_commas += 1
        j += 1
    x = x / (1000 ** scale_commas)

    pat = "".join(t for _, t in pattern_toks)
    mant_pat, exp_pat = pat, None
    if sci_pos is not None:
        m = re.search(r"[eE][+-]", pat)
        mant_pat, exp_pat = pat[:m.start()], pat[m.start():]

    if "/" in mant_pat:
        return prefix + _format_fraction(x, mant_pat) + suffix

    int_pat, _, dec_pat = mant_pat.partition(".")
    thousands = "," in int_pat
    int_pat = int_pat.replace(",", "")
    dec_places = len(re.sub(r"[^0#?]", "", dec_pat))

    exponent = 0
    if exp_pat is not None:
        if x != 0:
            exponent = int(math.floor(math.log10(abs(x))))
            int_digits = max(1, len(re.sub(r"[^0#?]", "", int_pat)))
            if int_digits > 1:  # engineering-style grouping e.g. ##0.0E+0
                exponent -= exponent % int_digits
            x = x / (10 ** exponent)
            if round(abs(x), dec_places) >= 10 ** max(1, int_digits):
                x /= 10
                exponent += 1

    rounded = f"{abs(x):.{dec_places}f}"
    int_str, _, dec_str = rounded.partition(".")
    if int_str == "0" and not int_pat.count("0"):
        int_str = ""
    min_int = int_pat.count("0")
    int_str = int_str.rjust(min_int, "0")
    if thousands and int_str:
        int_str = _group_thousands(int_str)
    # trim optional decimal places ('#') and pad '?' with spaces
    if dec_places:
        dec_chars = list(dec_str)
        placeholders = re.sub(r"[^0#?]", "", dec_pat)
        k = len(dec_chars) - 1
        while k >= 0 and dec_chars[k] == "0" and placeholders[k] in "#?":
            dec_chars[k] = " " if placeholders[k] == "?" else ""
            k -= 1
        dec_str = "".join(dec_chars)
        num = int_str + ("." + dec_str if dec_str.strip() or "." in mant_pat else "")
        if dec_str == "" and "." in dec_pat + ".":
            num = int_str + "."
    else:
        num = int_str + ("." if mant_pat.endswith(".") else "")
    if exp_pat is not None:
        sign_char = exp_pat[1]
        exp_digits = len(re.sub(r"[^0#?]", "", exp_pat))
        es = "-" if exponent < 0 else ("+" if sign_char == "+" else "")
        num += exp_pat[0].upper() + es + str(abs(exponent)).rjust(exp_digits, "0")
    return prefix + num + suffix


def _format_fraction(x: float, pat: str) -> str:
    whole_pat, _, den_pat = pat.partition("/")
    has_whole = " " in whole_pat.strip()
    sign = "-" if x < 0 else ""
    x = abs(x)
    whole = int(math.floor(x)) if has_whole else 0
    frac = x - whole
    if den_pat.strip().isdigit():
        den = int(den_pat.strip())
        num = round(frac * den)
    else:
        max_den = 10 ** len(re.sub(r"[^0#?]", "", den_pat)) - 1
        from fractions import Fraction
        f = Fraction(frac).limit_denominator(max(1, max_den))
        num, den = f.numerator, f.denominator
    if num == den and den:
        whole, num = whole + 1, 0
    if num == 0:
        return f"{sign}{whole}" if has_whole else f"{sign}0"
    left = f"{whole} " if has_whole and whole else ""
    return f"{sign}{left}{num}/{den}"


# --------------------------------------------------------------------------- dates

def _format_date(serial: float, body: str, elapsed: bool) -> str:
    try:
        dt = serial_to_datetime(serial)
    except Exception:
        return "#" * 8
    ampm = bool(re.search(r"(?i)am/pm|a/p", body))
    total_secs = round(serial * 86400)
    out: list[str] = []
    b = body
    j = 0
    after_hour = False                       # an "m" right after an hour code means minutes
    pending_month: Optional[tuple[int, int]] = None  # an "m"/"mm" that turns into minutes if "s" follows
    while j < len(b):
        ch = b[j]
        if ch == '"':
            e = b.find('"', j + 1)
            e = len(b) if e < 0 else e
            out.append(b[j + 1:e])
            j = e + 1
            continue
        if ch == "\\" and j + 1 < len(b):
            out.append(b[j + 1])
            j += 2
            continue
        if ch in "_*" and j + 1 < len(b):
            out.append(" " if ch == "_" else "")
            j += 2
            continue
        if ch == "[":
            e = b.find("]", j)
            e = len(b) if e < 0 else e
            tag = b[j + 1:e].lower()
            if tag.startswith("h"):
                out.append(str(total_secs // 3600).rjust(len(tag), "0"))
                after_hour = True
            elif tag.startswith("m"):
                out.append(str(total_secs // 60).rjust(len(tag), "0"))
            elif tag.startswith("s"):
                out.append(str(total_secs).rjust(len(tag), "0"))
            j = e + 1
            continue
        if b[j:j + 5].upper() == "AM/PM":
            out.append("AM" if dt.hour < 12 else "PM")
            j += 5
            continue
        if b[j:j + 3].upper() == "A/P":
            out.append("A" if dt.hour < 12 else "P")
            j += 3
            continue
        low = ch.lower()
        if low in "ymdhs":
            k = j
            while k < len(b) and b[k].lower() == low:
                k += 1
            n = k - j
            if low == "y":
                out.append(str(dt.year)[-2:] if n <= 2 else str(dt.year))
                pending_month = None
            elif low == "d":
                out.append(str(dt.day) if n == 1 else f"{dt.day:02d}" if n == 2 else
                           _DAYS[dt.weekday()][:3] if n == 3 else _DAYS[dt.weekday()])
                pending_month = None
            elif low == "h":
                h = dt.hour % 12 or 12 if ampm else dt.hour
                out.append(str(h) if n == 1 else f"{h:02d}")
                after_hour = True
                j = k
                continue
            elif low == "m":
                if after_hour and n <= 2:
                    out.append(str(dt.minute) if n == 1 else f"{dt.minute:02d}")
                else:
                    if n <= 2:
                        pending_month = (len(out), n)
                    out.append(str(dt.month) if n == 1 else f"{dt.month:02d}" if n == 2 else
                               _MONTHS[dt.month - 1][:3] if n == 3 else
                               _MONTHS[dt.month - 1][0] if n == 5 else _MONTHS[dt.month - 1])
            elif low == "s":
                if pending_month is not None:
                    idx, nn = pending_month
                    out[idx] = str(dt.minute) if nn == 1 else f"{dt.minute:02d}"
                    pending_month = None
                sec = dt.second if not elapsed else total_secs % 60
                out.append(str(sec) if n == 1 else f"{sec:02d}")
                if k + 1 < len(b) and b[k] == "." and b[k + 1] == "0":
                    e = k + 1
                    while e < len(b) and b[e] == "0":
                        e += 1
                    places = e - k - 1
                    frac = (serial * 86400) % 1
                    out.append("." + f"{frac:.{places}f}"[2:])
                    k = e
            after_hour = False
            j = k
            continue
        out.append(ch)
        j += 1
    return "".join(out)


# --------------------------------------------------------------------------- public API

def is_date_format(fmt: str) -> bool:
    if not fmt or fmt.lower() == "general":
        return False
    first = _parse_section(_split_sections(fmt)[0])
    return first.elapsed or _is_date_format(first.body)


def format_value(value: Any, fmt: str = "General") -> Formatted:
    """Render a cell value for display using an Excel format code."""
    if value is None:
        return Formatted("")
    if isinstance(value, ErrorValue):
        return Formatted(value.code)
    if isinstance(value, bool):
        return Formatted("TRUE" if value else "FALSE")
    fmt = fmt or "General"
    sections = [_parse_section(s) for s in _split_sections(fmt)]
    if isinstance(value, str):
        if len(sections) >= 4:
            sec = sections[3]
            return Formatted("".join(value if (k == "code" and t == "@") else t
                                     for k, t in _literal_and_tokens(sec.body)), sec.color)
        if "@" in sections[0].body and len(sections) == 1:
            return Formatted("".join(value if (k == "code" and t == "@") else t
                                     for k, t in _literal_and_tokens(sections[0].body)), sections[0].color)
        return Formatted(value)
    x = float(value)
    if math.isnan(x) or math.isinf(x):
        return Formatted("#NUM!")
    if fmt.strip().lower() == "general":
        return Formatted(format_general_number(x), None, True)
    sec, use_abs = _choose_section(sections, x)
    body = sec.body
    if body.strip().lower() == "general":
        txt = format_general_number(abs(x) if use_abs else x)
        return Formatted(txt, sec.color, True)
    if sec.elapsed or _is_date_format(body):
        if x < 0:
            return Formatted("#" * 10, sec.color, True)
        return Formatted(_format_date(x, body, sec.elapsed), sec.color, True)
    y = abs(x) if (use_abs or x < 0) else x
    text = _format_number_body(y, body)
    if x < 0 and not use_abs:
        # single-section format: Excel adds the minus sign itself (unless the result rounds to zero)
        if re.search(r"[1-9]", text):
            text = "-" + text
    return Formatted(text, sec.color, True)


# --------------------------------------------------------------------------- input parsing

_CURRENCY_RE = re.compile(r"^(-?)\s*([$€£¥₹])\s*(-?)([0-9][0-9,]*(?:\.[0-9]+)?|\.[0-9]+)$")
_NUM_RE = re.compile(r"^[+-]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)?(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?$")


@dataclass(frozen=True)
class ParsedInput:
    kind: str                      # empty | formula | number | bool | text | error
    value: Any = None
    formula: Optional[str] = None
    number_format: Optional[str] = None  # format to apply when the cell is still "General"


def parse_input(text: str) -> ParsedInput:
    """Interpret what a user typed into a cell, the way Excel does."""
    if text is None or text == "":
        return ParsedInput("empty")
    if text.startswith("'"):
        return ParsedInput("text", text[1:])
    if text.startswith("=") and len(text) > 1:
        return ParsedInput("formula", formula=text)
    s = text.strip()
    up = s.upper()
    if up in ("TRUE", "FALSE"):
        return ParsedInput("bool", up == "TRUE")
    from .formula.values import ALL_ERRORS
    if up in ALL_ERRORS:
        return ParsedInput("error", ALL_ERRORS[up])
    if s and _NUM_RE.match(s) and any(ch.isdigit() for ch in s):
        v = float(s.replace(",", ""))
        fmt = "#,##0" if "," in s else None
        if fmt and "." in s:
            fmt = "#,##0." + "0" * len(s.split(".")[1])
        if "e" in s.lower():
            fmt = "0.00E+00"
        return ParsedInput("number", v, number_format=fmt)
    if s.endswith("%"):
        body = s[:-1].strip()
        if _NUM_RE.match(body) and any(ch.isdigit() for ch in body):
            v = float(body.replace(",", "")) / 100
            decimals = len(body.split(".")[1]) if "." in body else 0
            return ParsedInput("number", v, number_format="0" + ("." + "0" * decimals if decimals else "") + "%")
    m = _CURRENCY_RE.match(s)
    if m:
        neg = bool(m.group(1) or m.group(3))
        v = float(m.group(4).replace(",", ""))
        sym = m.group(2)
        decimals = 2 if "." in m.group(4) else 0
        fmt = f"{sym}#,##0" + ("." + "0" * decimals if decimals else "")
        return ParsedInput("number", -v if neg else v, number_format=fmt)
    d = parse_date_text(s)
    if d is not None:
        if d < 1 and ":" in s:
            fmt = "h:mm:ss" if s.count(":") == 2 else "h:mm"
            if s.upper().endswith(("AM", "PM")):
                fmt += " AM/PM"
        elif d % 1:
            fmt = "m/d/yyyy h:mm"
        elif re.match(r"^\d{4}-\d{2}-\d{2}$", s):
            fmt = "yyyy-mm-dd"
        elif re.match(r"^\d{1,2}-[A-Za-z]{3}-\d{2,4}$", s):
            fmt = "d-mmm-yy"
        else:
            fmt = "m/d/yyyy"
        return ParsedInput("number", d, number_format=fmt)
    return ParsedInput("text", text)


# --------------------------------------------------------------------------- format editing helpers

def _adjust_section(sec: str, delta: int) -> str:
    """Add/remove one decimal place in one format section, leaving literals alone."""
    i, in_q = 0, False
    # find the last digit placeholder that is outside quotes/brackets
    positions = []
    while i < len(sec):
        ch = sec[i]
        if ch == '"':
            in_q = not in_q
        elif ch == "[" and not in_q:
            j = sec.find("]", i)
            i = len(sec) if j < 0 else j + 1
            continue
        elif ch == "\\" and not in_q:
            i += 2
            continue
        elif not in_q and ch in "0#?.":
            positions.append(i)
        i += 1
    if not positions:
        return sec
    dot = next((p for p in positions if sec[p] == "."), None)
    last = positions[-1]
    if delta > 0:
        if dot is None:
            return sec[:last + 1] + ".0" + sec[last + 1:]
        return sec[:last + 1] + "0" + sec[last + 1:]
    if dot is None:
        return sec
    decimals = [p for p in positions if p > dot]
    if not decimals:
        return sec[:dot] + sec[dot + 1:]
    drop = decimals[-1]
    new = sec[:drop] + sec[drop + 1:]
    if len(decimals) == 1:  # removing the last decimal also removes the point
        new = new[:dot] + new[dot + 1:]
    return new


def adjust_decimals(fmt: str, delta: int, sample: Any = None) -> str:
    """Increase (delta=1) or decrease (delta=-1) decimal places, like Excel's ribbon buttons."""
    if not fmt or fmt.strip().lower() == "general":
        if isinstance(sample, (int, float)) and not isinstance(sample, bool):
            text = format_general_number(float(sample))
            places = len(text.split(".")[1]) if "." in text and "E" not in text else 0
        else:
            places = 0
        places = max(0, min(15, places + delta))
        return "0" + ("." + "0" * places if places else "")
    if is_date_format(fmt):
        return fmt
    return ";".join(_adjust_section(s, delta) for s in _split_sections(fmt))
