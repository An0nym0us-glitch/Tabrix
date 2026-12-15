"""SVG icon loading with theme-aware recolouring."""
from __future__ import annotations

import logging
from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from tabrix.core.paths import assets_dir

log = logging.getLogger(__name__)

_current_color = "#3B4149"
_disabled_color = "#A0A6AE"


def set_icon_colors(normal: str, disabled: str) -> None:
    global _current_color, _disabled_color
    _current_color, _disabled_color = normal, disabled
    _icon.cache_clear()


@lru_cache(maxsize=1024)
def _svg_bytes(name: str) -> bytes:
    path = assets_dir() / "icons" / f"{name}.svg"
    try:
        return path.read_bytes()
    except OSError:
        log.warning("Icon not found: %s", path)
        return b""


def _render(data: bytes, size: int, color: str, dpr: float = 2.0) -> QPixmap:
    svg = data.replace(b"currentColor", color.encode())
    renderer = QSvgRenderer(QByteArray(svg))
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(dpr)
    p = QPainter(pm)
    renderer.render(p, QRectF(0, 0, size, size))
    p.end()
    return pm


@lru_cache(maxsize=1024)
def _icon(name: str, color: str | None) -> QIcon:
    data = _svg_bytes(name)
    icon = QIcon()
    if not data:
        return icon
    col = color or _current_color
    for size in (16, 20, 24, 32):
        icon.addPixmap(_render(data, size, col), QIcon.Normal, QIcon.Off)
        icon.addPixmap(_render(data, size, _disabled_color), QIcon.Disabled, QIcon.Off)
    return icon


def icon(name: str, color: str | None = None) -> QIcon:
    """Themed icon by Lucide name, e.g. ``icon('bold')``. ``color`` overrides the theme colour."""
    return _icon(name, color)


def set_button_icon(button, name: str) -> None:
    """Give a button a themed icon that :func:`retint` can refresh after a theme change."""
    button.setProperty("tabrixIcon", name)
    button.setIcon(icon(name))


def retint(root) -> None:
    """Re-apply themed icons to every widget under ``root`` that was set with :func:`set_button_icon`."""
    from PySide6.QtWidgets import QAbstractButton
    for w in root.findChildren(QAbstractButton):
        name = w.property("tabrixIcon")
        if name:
            w.setIcon(icon(name))


def logo_pixmap(size: int) -> QPixmap:
    path = assets_dir() / "branding" / "tabrix-logo.svg"
    try:
        data = path.read_bytes()
    except OSError:
        return QPixmap()
    renderer = QSvgRenderer(QByteArray(data))
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(2.0)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    renderer.render(p, QRectF(0, 0, size, size))
    p.end()
    return pm


def app_icon() -> QIcon:
    ic = QIcon()
    for s in (16, 24, 32, 48, 64, 128, 256):
        ic.addPixmap(logo_pixmap(s))
    return ic


ICON_SIZE_SMALL = QSize(16, 16)
ICON_SIZE_LARGE = QSize(30, 30)
