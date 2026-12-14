"""Pratt parser producing a small AST from formula tokens.

Operator precedence follows Excel (highest first):
  unary minus/plus  >  %  >  ^  >  * /  >  + -  >  &  >  = <> < > <= >=
Note that, as in Excel, ``-2^2`` evaluates to 4.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from .tokenizer import (BOOL, COMMA, ERROR, FUNC, LPAREN, NAME, NUMBER, OP, REF, RPAREN, STRING, WS, RefInfo,
                        Token, tokenize)


class ParseError(ValueError):
    pass


@dataclass
class Node:
    pass


@dataclass
class Num(Node):
    value: float


@dataclass
class Str(Node):
    value: str


@dataclass
class Bool(Node):
    value: bool


@dataclass
class Err(Node):
    code: str


@dataclass
class Ref(Node):
    ref: RefInfo


@dataclass
class Name(Node):
    name: str


@dataclass
class Missing(Node):
    """An omitted function argument, e.g. the middle of ``IF(A1,,0)``."""


@dataclass
class Func(Node):
    name: str
    args: list[Node]


@dataclass
class Unary(Node):
    op: str
    operand: Node


@dataclass
class Binary(Node):
    op: str
    left: Node
    right: Node


@dataclass
class Percent(Node):
    operand: Node


_BINARY_BP = {
    "=": 10, "<>": 10, "<": 10, ">": 10, "<=": 10, ">=": 10,
    "&": 20,
    "+": 30, "-": 30,
    "*": 40, "/": 40,
    "^": 50,
}
_PERCENT_BP = 60
_UNARY_BP = 70


class _Parser:
    def __init__(self, tokens: list[Token]):
        self.toks = [t for t in tokens if t.kind != WS]
        self.i = 0

    def peek(self) -> Optional[Token]:
        return self.toks[self.i] if self.i < len(self.toks) else None

    def next(self) -> Token:
        t = self.peek()
        if t is None:
            raise ParseError("Formula ends unexpectedly")
        self.i += 1
        return t

    def expect(self, kind: str) -> Token:
        t = self.next()
        if t.kind != kind:
            raise ParseError(f"Expected {kind.lower()} but found '{t.text}'")
        return t

    def parse(self) -> Node:
        if not self.toks:
            raise ParseError("Empty formula")
        node = self.expr(0)
        t = self.peek()
        if t is not None:
            raise ParseError(f"Unexpected '{t.text}' at position {t.pos + 1}")
        return node

    def expr(self, min_bp: int) -> Node:
        left = self.prefix()
        while True:
            t = self.peek()
            if t is None or t.kind != OP:
                break
            if t.text == "%":
                if _PERCENT_BP < min_bp:
                    break
                self.next()
                left = Percent(left)
                continue
            bp = _BINARY_BP.get(t.text)
            if bp is None or bp <= min_bp:
                break
            self.next()
            # all binary operators are left-associative in Excel (including ^)
            right = self.expr(bp)
            left = Binary(t.text, left, right)
        return left

    def prefix(self) -> Node:
        t = self.next()
        k = t.kind
        if k == NUMBER:
            return Num(float(t.text))
        if k == STRING:
            return Str(t.text)
        if k == BOOL:
            return Bool(t.text == "TRUE")
        if k == ERROR:
            return Err(t.text)
        if k == REF:
            return Ref(t.ref)
        if k == NAME:
            return Name(t.text)
        if k == OP and t.text in ("-", "+"):
            operand = self.expr(_UNARY_BP)
            return Unary(t.text, operand)
        if k == LPAREN:
            node = self.expr(0)
            self.expect(RPAREN)
            return node
        if k == FUNC:
            self.expect(LPAREN)
            args: list[Node] = []
            if self.peek() is not None and self.peek().kind == RPAREN:
                self.next()
                return Func(t.text, args)
            while True:
                nt = self.peek()
                if nt is not None and nt.kind in (COMMA, RPAREN):
                    args.append(Missing())
                else:
                    args.append(self.expr(0))
                sep = self.next()
                if sep.kind == RPAREN:
                    break
                if sep.kind != COMMA:
                    raise ParseError(f"Expected ',' or ')' but found '{sep.text}'")
            return Func(t.text, args)
        raise ParseError(f"Unexpected '{t.text}' at position {t.pos + 1}")


def parse(formula: str) -> Node:
    """Parse formula text (with or without the leading '=')."""
    src = formula[1:] if formula.startswith("=") else formula
    return _Parser(tokenize(src)).parse()


def walk(node: Node):
    """Yield every node in the tree (pre-order)."""
    stack: list[Any] = [node]
    while stack:
        n = stack.pop()
        yield n
        if isinstance(n, Func):
            stack.extend(reversed(n.args))
        elif isinstance(n, Binary):
            stack.append(n.right)
            stack.append(n.left)
        elif isinstance(n, (Unary, Percent)):
            stack.append(n.operand)
