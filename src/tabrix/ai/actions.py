"""Spreadsheet actions proposed by the assistant.

A model may include a fenced block in its reply::

    ```tabrix-actions
    [{"action": "set_formula", "cell": "C2", "formula": "=A2*B2"}]
    ```

TABRIX parses and validates the block, shows the user exactly what will
change, and applies it only after confirmation, as a single undoable step,
through the same Document API the UI uses. Unknown or malformed actions are
rejected; nothing is executed implicitly.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from tabrix.engine.address import CellRange, parse_cell, parse_range
from tabrix.engine.document import Document, check_formula
from tabrix.engine.sheet import Sheet
from tabrix.engine.sortfilter import SortKey

_BLOCK_RE = re.compile(r"```tabrix-actions\s*\n(.*?)```", re.DOTALL)
MAX_ACTIONS = 50
MAX_CELLS_PER_ACTION = 10_000

ACTION_SCHEMA_DOC = """\
Available actions (JSON objects in a ```tabrix-actions block):
- {"action":"set_values","range":"A1","values":[["Name","Total"],["a",1]]}
- {"action":"set_formula","cell":"C2","formula":"=A2*B2"}
- {"action":"fill_formula","range":"C2:C20","formula":"=A2*B2"}   (relative refs adjust per row)
- {"action":"format","range":"A1:B1","bold":true,"italic":false,"fill":"#FFF2CC","color":"#000000","number_format":"0.00%"}
- {"action":"sort","range":"A1:C20","column":"B","ascending":true,"header":true}
- {"action":"insert_rows","at":5,"count":1}   (row numbers are 1-based)
- {"action":"add_sheet","name":"Summary"}
"""


class ActionError(ValueError):
    pass


@dataclass
class Action:
    kind: str
    data: dict[str, Any]

    def describe(self) -> str:
        d = self.data
        if self.kind == "set_values":
            rows = d["values"]
            return f"Enter {sum(len(r) for r in rows)} value(s) starting at {d['range']}"
        if self.kind == "set_formula":
            return f"Set {d['cell']} to {d['formula']}"
        if self.kind == "fill_formula":
            return f"Fill {d['range']} with {d['formula']}"
        if self.kind == "format":
            props = ", ".join(f"{k}={v}" for k, v in d.items() if k not in ("action", "range"))
            return f"Format {d['range']} ({props})"
        if self.kind == "sort":
            return f"Sort {d['range']} by column {d['column']} {'ascending' if d.get('ascending', True) else 'descending'}"
        if self.kind == "insert_rows":
            return f"Insert {d.get('count', 1)} row(s) at row {d['at']}"
        if self.kind == "add_sheet":
            return f"Add sheet '{d['name']}'"
        return self.kind


def extract_actions(reply: str) -> list[Action]:
    """Find and validate all action blocks in a model reply. Raises ActionError if a block is invalid."""
    actions: list[Action] = []
    for block in _BLOCK_RE.findall(reply):
        try:
            data = json.loads(block)
        except json.JSONDecodeError as exc:
            raise ActionError(f"The proposed actions are not valid JSON: {exc}")
        if isinstance(data, dict):
            data = [data]
        if not isinstance(data, list):
            raise ActionError("The proposed actions must be a list.")
        for item in data:
            actions.append(validate_action(item))
    if len(actions) > MAX_ACTIONS:
        raise ActionError(f"Too many actions proposed ({len(actions)}; limit {MAX_ACTIONS}).")
    return actions


def strip_action_blocks(reply: str) -> str:
    return _BLOCK_RE.sub("", reply).strip()


def _range(v: Any, field_name: str) -> CellRange:
    if not isinstance(v, str):
        raise ActionError(f"'{field_name}' must be an A1 reference.")
    try:
        rng = parse_range(v)
    except ValueError:
        raise ActionError(f"'{v}' is not a valid range.")
    if rng.area > MAX_CELLS_PER_ACTION:
        raise ActionError(f"Range {v} is too large for an assistant action.")
    return rng


def validate_action(item: Any) -> Action:
    if not isinstance(item, dict) or not isinstance(item.get("action"), str):
        raise ActionError("Each action must be an object with an 'action' field.")
    kind = item["action"]
    if kind == "set_values":
        _range(item.get("range"), "range")
        vals = item.get("values")
        if not isinstance(vals, list) or not all(isinstance(r, list) for r in vals):
            raise ActionError("'values' must be a list of rows.")
        if sum(len(r) for r in vals) > MAX_CELLS_PER_ACTION:
            raise ActionError("Too many values in one action.")
        for row in vals:
            for v in row:
                if not (v is None or isinstance(v, (str, int, float, bool))):
                    raise ActionError("Values must be text, numbers, booleans or null.")
                if isinstance(v, str) and v.startswith("="):
                    check_formula(v)
    elif kind == "set_formula":
        try:
            parse_cell(str(item.get("cell", "")))
        except ValueError:
            raise ActionError("'cell' must be a single cell like C2.")
        f = item.get("formula")
        if not isinstance(f, str) or not f.startswith("="):
            raise ActionError("'formula' must start with '='.")
        check_formula(f)
    elif kind == "fill_formula":
        _range(item.get("range"), "range")
        f = item.get("formula")
        if not isinstance(f, str) or not f.startswith("="):
            raise ActionError("'formula' must start with '='.")
        check_formula(f)
    elif kind == "format":
        _range(item.get("range"), "range")
        for key in ("fill", "color"):
            v = item.get(key)
            if v is not None and not (isinstance(v, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", v)):
                raise ActionError(f"'{key}' must be a colour like #FFAA00.")
        for key in ("bold", "italic", "underline"):
            if key in item and not isinstance(item[key], bool):
                raise ActionError(f"'{key}' must be true or false.")
        if "number_format" in item and not isinstance(item["number_format"], str):
            raise ActionError("'number_format' must be a format code string.")
    elif kind == "sort":
        _range(item.get("range"), "range")
        col = item.get("column")
        if not isinstance(col, str) or not col.isalpha():
            raise ActionError("'column' must be a column letter.")
    elif kind == "insert_rows":
        at, count = item.get("at"), item.get("count", 1)
        if not isinstance(at, int) or at < 1 or not isinstance(count, int) or not 1 <= count <= 1000:
            raise ActionError("'at' must be a row number and 'count' between 1 and 1000.")
    elif kind == "add_sheet":
        if not isinstance(item.get("name"), str):
            raise ActionError("'name' must be a string.")
        from tabrix.engine.workbook import Workbook
        err = Workbook.validate_sheet_name(item["name"])
        if err:
            raise ActionError(err)
    else:
        raise ActionError(f"Unknown action '{kind}'.")
    return Action(kind, dict(item))


def apply_actions(doc: Document, sheet: Sheet, actions: list[Action]) -> None:
    """Apply validated actions as one undo step ("AI Assistant")."""
    from tabrix.engine.address import letters_to_col
    with doc.group("AI Assistant"):
        for act in actions:
            d = act.data
            if act.kind == "set_values":
                rng = parse_range(d["range"])
                for i, row in enumerate(d["values"]):
                    for j, v in enumerate(row):
                        text = "" if v is None else ("TRUE" if v is True else "FALSE" if v is False else str(v))
                        doc.set_input(sheet, rng.r1 + i, rng.c1 + j, text)
            elif act.kind == "set_formula":
                r, c = parse_cell(d["cell"])
                doc.set_input(sheet, r, c, d["formula"])
            elif act.kind == "fill_formula":
                rng = parse_range(d["range"])
                cells = list(rng.cells())
                doc.set_input_many(sheet, cells, d["formula"], label="AI Assistant")
            elif act.kind == "format":
                changes = {k: d[k] for k in ("bold", "italic", "underline", "fill", "color", "number_format") if k in d}
                if changes:
                    doc.apply_style(sheet, [parse_range(d["range"])], **changes)
            elif act.kind == "sort":
                rng = parse_range(d["range"])
                doc.sort(sheet, rng, [SortKey(letters_to_col(d["column"]), bool(d.get("ascending", True)))],
                         bool(d.get("header", False)))
            elif act.kind == "insert_rows":
                doc.insert_rows(sheet, d["at"] - 1, d.get("count", 1))
            elif act.kind == "add_sheet":
                doc.add_sheet(d["name"])
