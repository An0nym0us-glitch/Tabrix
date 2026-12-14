"""Cell styles. Styles are immutable and interned so many cells share one object."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Optional

H_ALIGNS = ("general", "left", "center", "right")
V_ALIGNS = ("top", "center", "bottom")
BORDER_STYLES = ("thin", "medium", "thick", "dashed", "dotted", "double")


@dataclass(frozen=True)
class BorderSide:
    style: str = "thin"
    color: str = "#000000"


@dataclass(frozen=True)
class CellStyle:
    font_family: Optional[str] = None   # None -> workbook default
    font_size: Optional[float] = None   # None -> workbook default
    bold: bool = False
    italic: bool = False
    underline: bool = False
    strike: bool = False
    color: Optional[str] = None         # text colour "#RRGGBB"
    fill: Optional[str] = None          # background colour "#RRGGBB"
    h_align: str = "general"
    v_align: str = "bottom"
    wrap: bool = False
    indent: int = 0
    number_format: str = "General"
    border_top: Optional[BorderSide] = None
    border_bottom: Optional[BorderSide] = None
    border_left: Optional[BorderSide] = None
    border_right: Optional[BorderSide] = None

    def with_(self, **changes) -> "CellStyle":
        return intern_style(replace(self, **changes))

    @property
    def is_default(self) -> bool:
        return self == DEFAULT_STYLE


DEFAULT_STYLE = CellStyle()
_POOL: dict[CellStyle, CellStyle] = {DEFAULT_STYLE: DEFAULT_STYLE}


def intern_style(style: CellStyle) -> CellStyle:
    existing = _POOL.get(style)
    if existing is not None:
        return existing
    _POOL[style] = style
    return style
