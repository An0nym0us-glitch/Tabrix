"""Persistent application settings stored as JSON (``config/settings.json``)."""
from __future__ import annotations

import copy
import json
import logging
import os
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

DEFAULTS: dict[str, Any] = {
    "general": {
        "recent_files": [],
        "max_recent_files": 10,
        "confirm_on_close": True,
        "restore_window_geometry": True,
        "window_geometry": None,
    },
    "appearance": {
        "theme": "light",            # light | dark | system
        "show_formula_bar": True,
        "show_status_bar": True,
        "ribbon_collapsed": False,
    },
    "spreadsheet": {
        "default_font_family": "Calibri",
        "default_font_size": 11,
        "default_sheet_count": 1,
        "enter_moves": "down",       # down | right | none
        "show_gridlines": True,
        "default_zoom": 100,
    },
    "ai": {
        "models_dir": None,          # None -> <root>/models
        "active_edition": "lite",    # standard | lite
        "selected": {"standard": None, "lite": None},  # model folder names
        "verify_checksums_on_import": True,
        "include_sheet_context": True,
        "max_context_cells": 400,
        "panel_visible": False,
    },
}


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


class Config:
    """Small typed-ish wrapper around a nested dict with dotted-key access."""

    def __init__(self, path: Path):
        self.path = path
        self.data: dict[str, Any] = copy.deepcopy(DEFAULTS)
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            return
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                stored = json.load(fh)
            if isinstance(stored, dict):
                self.data = _merge(DEFAULTS, stored)
        except (OSError, ValueError) as exc:
            log.error("Could not read settings from %s (%s); using defaults", self.path, exc)
            try:
                self.path.replace(self.path.with_suffix(".json.corrupt"))
            except OSError:
                pass

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh, indent=2)
            os.replace(tmp, self.path)
        except OSError as exc:
            log.error("Could not save settings to %s: %s", self.path, exc)

    def get(self, key: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in key.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def set(self, key: str, value: Any) -> None:
        parts = key.split(".")
        node = self.data
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value

    def add_recent_file(self, path: str) -> None:
        recent = [p for p in self.get("general.recent_files", []) if p != path]
        recent.insert(0, path)
        self.set("general.recent_files", recent[: int(self.get("general.max_recent_files", 10))])
