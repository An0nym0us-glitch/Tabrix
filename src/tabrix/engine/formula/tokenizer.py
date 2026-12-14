"""Formula tokenizer.

Tokens keep their source position so references can be rewritten in place
(copy/paste offsets, inserted/deleted rows, renamed sheets) without
reformatting the user's formula text.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from tabrix.engine.address import MAX_COLS, MAX_ROWS, letters_to_col

NUMBER, STRING, BOOL, ERROR, REF, FUNC, NAME, OP, LPAREN, RPAREN, COMMA, WS = (
    "NUMBER", "STRING", "BOOL", "ERROR", "REF", "FUNC", "NAME", "OP", "LPAREN", "RPAREN", "COMMA", "WS")


class TokenizeError(ValueError):
    pass


@dataclass
class RefInfo:
    """A parsed cell/range reference. ``r2``/``c2`` equal ``r1``/``c1`` for a single cell."""
    sheet: Optional[str]
    r1: int
    c1: int
    r2: int
    c2: int
    abs_r1: bool = False
    abs_c1: bool = False
    abs_r2: bool = False
    abs_c2: bool = False
    kind: str = "cell"      # cell | range | cols | rows

    @property
    def is_single(self) -> bool:
        return self.kind == "cell"


@dataclass
class Token:
    kind: str
    text: str
    pos: int
    ref: Optional[RefInfo] = field(default=None, repr=False)


_SHEET_Q = r"'(?:[^']|'')+'!"
_SHEET_U = r"[A-Za-z_À-￿][A-Za-z0-9_.À-￿]*!"
_CELL = r"\$?[A-Za-z]{1,3}\$?[0-9]{1,7}"
_REF_BODY = rf"(?:{_CELL}(?::{_CELL})?|\$?[A-Za-z]{{1,3}}:\$?[A-Za-z]{{1,3}}|\$?[0-9]{{1,7}}:\$?[0-9]{{1,7}})"
_REF_RE = re.compile(rf"(?P<sheet>{_SHEET_Q}|{_SHEET_U})?(?P<body>{_REF_BODY})(?![A-Za-z0-9_(])")
_NUMBER_RE = re.compile(r"(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_NAME_RE = re.compile(r"[A-Za-z_\\][A-Za-z0-9_.]*")
_ERROR_RE = re.compile(r"#(?:DIV/0!|VALUE!|REF!|NAME\?|N/A|NUM!|NULL!)", re.IGNORECASE)
_CELL_PART = re.compile(r"(\$?)([A-Za-z]{1,3})(\$?)([0-9]{1,7})")


def _parse_sheet(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    raw = raw[:-1]  # drop '!'
    if raw.startswith("'"):
        return raw[1:-1].replace("''", "'")
    return raw


def parse_ref_body(sheet: Optional[str], body: str) -> Optional[RefInfo]:
    parts = body.split(":")
    if len(parts) == 1:
        m = _CELL_PART.fullmatch(parts[0])
        if not m:
            return None
        c, r = letters_to_col(m.group(2)), int(m.group(4)) - 1
        if not (0 <= r < MAX_ROWS and 0 <= c < MAX_COLS):
            return None
        return RefInfo(sheet, r, c, r, c, bool(m.group(3)), bool(m.group(1)), bool(m.group(3)), bool(m.group(1)), "cell")
    a, b = parts
    ma, mb = _CELL_PART.fullmatch(a), _CELL_PART.fullmatch(b)
    if ma and mb:
        r1, c1 = int(ma.group(4)) - 1, letters_to_col(ma.group(2))
        r2, c2 = int(mb.group(4)) - 1, letters_to_col(mb.group(2))
        if not all(0 <= r < MAX_ROWS for r in (r1, r2)) or not all(0 <= c < MAX_COLS for c in (c1, c2)):
            return None
        return RefInfo(sheet, r1, c1, r2, c2, bool(ma.group(3)), bool(ma.group(1)), bool(mb.group(3)),
                       bool(mb.group(1)), "range")
    a_abs, b_abs = a.startswith("$"), b.startswith("$")
    a, b = a.lstrip("$"), b.lstrip("$")
    if a.isalpha() and b.isalpha():
        c1, c2 = letters_to_col(a), letters_to_col(b)
        if not (c1 < MAX_COLS and c2 < MAX_COLS):
            return None
        return RefInfo(sheet, 0, c1, MAX_ROWS - 1, c2, True, a_abs, True, b_abs, "cols")
    if a.isdigit() and b.isdigit():
        r1, r2 = int(a) - 1, int(b) - 1
        if not (0 <= r1 < MAX_ROWS and 0 <= r2 < MAX_ROWS):
            return None
        return RefInfo(sheet, r1, 0, r2, MAX_COLS - 1, a_abs, True, b_abs, True, "rows")
    return None


def tokenize(src: str) -> list[Token]:
    """Tokenize formula text *without* the leading '='."""
    tokens: list[Token] = []
    i, n = 0, len(src)
    while i < n:
        ch = src[i]
        if ch.isspace():
            j = i
            while j < n and src[j].isspace():
                j += 1
            tokens.append(Token(WS, src[i:j], i))
            i = j
            continue
        if ch == '"':
            j = i + 1
            buf = []
            while True:
                if j >= n:
                    raise TokenizeError("Unterminated text string")
                if src[j] == '"':
                    if j + 1 < n and src[j + 1] == '"':
                        buf.append('"')
                        j += 2
                        continue
                    j += 1
                    break
                buf.append(src[j])
                j += 1
            tokens.append(Token(STRING, "".join(buf), i))
            i = j
            continue
        if ch == "#":
            m = _ERROR_RE.match(src, i)
            if not m:
                raise TokenizeError(f"Unknown error literal at position {i + 1}")
            tokens.append(Token(ERROR, m.group(0).upper(), i))
            i = m.end()
            continue
        # references (must be tried before numbers for row ranges like 1:3, and before names)
        m = _REF_RE.match(src, i)
        if m:
            info = parse_ref_body(_parse_sheet(m.group("sheet")), m.group("body"))
            if info is not None:
                tokens.append(Token(REF, m.group(0), i, info))
                i = m.end()
                continue
        if ch.isdigit() or (ch == "." and i + 1 < n and src[i + 1].isdigit()):
            m = _NUMBER_RE.match(src, i)
            tokens.append(Token(NUMBER, m.group(0), i))
            i = m.end()
            continue
        if ch == "'":
            raise TokenizeError(f"Invalid sheet reference at position {i + 1}")
        m = _NAME_RE.match(src, i)
        if m:
            name = m.group(0)
            j = m.end()
            k = j
            while k < n and src[k] == " ":
                k += 1
            if k < n and src[k] == "(":
                tokens.append(Token(FUNC, name.upper(), i))
            elif name.upper() in ("TRUE", "FALSE"):
                tokens.append(Token(BOOL, name.upper(), i))
            else:
                tokens.append(Token(NAME, name, i))
            i = j
            continue
        two = src[i:i + 2]
        if two in ("<=", ">=", "<>"):
            tokens.append(Token(OP, two, i))
            i += 2
            continue
        if ch in "+-*/^&=<>%":
            tokens.append(Token(OP, ch, i))
            i += 1
            continue
        if ch == "(":
            tokens.append(Token(LPAREN, ch, i))
        elif ch == ")":
            tokens.append(Token(RPAREN, ch, i))
        elif ch in ",;":
            tokens.append(Token(COMMA, ",", i))
        else:
            raise TokenizeError(f"Unexpected character {ch!r} at position {i + 1}")
        i += 1
    return tokens
