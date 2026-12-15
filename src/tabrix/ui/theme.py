"""Light and dark themes: colour palettes, Qt palette and the application style sheet."""
from __future__ import annotations

import logging
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtGui import QColor, QFont, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication

from tabrix.core.paths import assets_dir

log = logging.getLogger(__name__)

BRAND = "#0E8A6E"
BRAND_DARK = "#0B5E6E"


@dataclass(frozen=True)
class Theme:
    name: str
    dark: bool
    window: str            # main background (ribbon body)
    surface: str           # panels, dialogs
    surface_alt: str       # hover / alternate
    border: str
    border_strong: str
    text: str
    text_muted: str
    accent: str
    accent_text: str
    accent_soft: str       # selected tab / hover tint
    titlebar: str
    titlebar_text: str
    icon: str
    # grid
    grid_bg: str
    grid_line: str
    header_bg: str
    header_text: str
    header_sel_bg: str
    header_sel_text: str
    header_border: str
    selection_fill: str    # translucent rgba
    selection_border: str
    danger: str
    warning: str
    success: str


LIGHT = Theme(
    name="light", dark=False,
    window="#F3F4F6", surface="#FFFFFF", surface_alt="#E9EBEE", border="#D5D8DD", border_strong="#B9BEC6",
    text="#1F2328", text_muted="#5F6670", accent=BRAND, accent_text="#FFFFFF", accent_soft="#DDF2EC",
    titlebar=BRAND, titlebar_text="#FFFFFF", icon="#3B4149",
    grid_bg="#FFFFFF", grid_line="#E1E3E6", header_bg="#F5F6F7", header_text="#3B4149",
    header_sel_bg="#D2ECE5", header_sel_text="#0B5E4C", header_border="#D0D3D8",
    selection_fill="rgba(14,138,110,0.12)", selection_border=BRAND,
    danger="#C4314B", warning="#B7791F", success="#16825D",
)

DARK = Theme(
    name="dark", dark=True,
    window="#1E1F22", surface="#26282C", surface_alt="#32353A", border="#3A3D43", border_strong="#4A4E55",
    text="#E6E7E9", text_muted="#A3A8B0", accent="#22B38F", accent_text="#0B1512", accent_soft="#1F3A34",
    titlebar="#141517", titlebar_text="#E6E7E9", icon="#C9CDD3",
    grid_bg="#1B1C1F", grid_line="#2F3237", header_bg="#24262A", header_text="#B9BEC6",
    header_sel_bg="#1F4A40", header_sel_text="#9BE7D3", header_border="#373A40",
    selection_fill="rgba(34,179,143,0.18)", selection_border="#22B38F",
    danger="#F07B8E", warning="#E5B567", success="#5BD1A6",
)

THEMES = {"light": LIGHT, "dark": DARK}


def system_prefers_dark() -> bool:
    hints = QGuiApplication.styleHints()
    try:
        from PySide6.QtCore import Qt
        return hints.colorScheme() == Qt.ColorScheme.Dark
    except AttributeError:
        return False


def resolve_theme(name: str) -> Theme:
    if name == "system":
        return DARK if system_prefers_dark() else LIGHT
    return THEMES.get(name, LIGHT)


def ui_font_family() -> str:
    if sys.platform.startswith("win"):
        return "Segoe UI"
    if sys.platform == "darwin":
        return ".AppleSystemUIFont"
    return "Inter"


def qcolor(spec: str) -> QColor:
    if spec.startswith("rgba("):
        r, g, b, a = (x.strip() for x in spec[5:-1].split(","))
        c = QColor(int(r), int(g), int(b))
        c.setAlphaF(float(a))
        return c
    return QColor(spec)


def apply_theme(app: QApplication, theme: Theme) -> None:
    app.setStyle("Fusion")
    pal = QPalette()
    roles = {
        QPalette.Window: theme.window, QPalette.WindowText: theme.text, QPalette.Base: theme.surface,
        QPalette.AlternateBase: theme.surface_alt, QPalette.ToolTipBase: theme.surface, QPalette.ToolTipText: theme.text,
        QPalette.Text: theme.text, QPalette.Button: theme.surface, QPalette.ButtonText: theme.text,
        QPalette.Highlight: theme.accent, QPalette.HighlightedText: theme.accent_text, QPalette.Link: theme.accent,
        QPalette.PlaceholderText: theme.text_muted, QPalette.Mid: theme.border, QPalette.Midlight: theme.surface_alt,
        QPalette.Dark: theme.border_strong, QPalette.Light: theme.surface,
    }
    for role, color in roles.items():
        pal.setColor(role, QColor(color))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, QColor(theme.text_muted))
    app.setPalette(pal)
    font = QFont(ui_font_family())
    font.setPointSizeF(9.0 if sys.platform.startswith("win") else 9.5)
    app.setFont(font)
    app.setStyleSheet(stylesheet(theme))


def tinted_icon_file(name: str, color: str) -> str:
    """Write a recoloured copy of an icon for use in style sheets (QSS needs a file URL).

    Returns a forward-slash path (works in QSS on Windows too), or "" if unavailable.
    """
    try:
        data = (assets_dir() / "icons" / f"{name}.svg").read_bytes()
        out_dir = Path(tempfile.gettempdir()) / "tabrix-qss"
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"{name}-{color.lstrip('#')}.svg"
        if not out.exists():
            out.write_bytes(data.replace(b"currentColor", color.encode()))
        return out.as_posix()
    except OSError as e:
        log.warning("Could not prepare style sheet icon %s: %s", name, e)
        return ""


def stylesheet(t: Theme) -> str:
    chevron = tinted_icon_file("chevron-down", t.icon)
    return f"""
QWidget {{ color: {t.text}; }}
QMainWindow, QDialog {{ background: {t.window}; }}
QToolTip {{ background: {t.surface}; color: {t.text}; border: 1px solid {t.border}; padding: 4px 6px; }}

/* ---------- title / quick access bar ---------- */
#TitleBar {{ background: {t.titlebar}; }}
#TitleBar QLabel {{ color: {t.titlebar_text}; }}
#TitleBar QToolButton {{ background: transparent; border: none; border-radius: 4px; padding: 3px; }}
#TitleBar QToolButton:hover {{ background: rgba(255,255,255,0.16); }}
#AppTitle {{ font-weight: 600; letter-spacing: 1px; }}

/* ---------- ribbon ---------- */
#RibbonTabs {{ background: {t.window}; border-bottom: 1px solid {t.border}; }}
#RibbonTabs QPushButton {{ background: transparent; border: none; padding: 6px 12px 7px 12px; color: {t.text};
    border-bottom: 3px solid transparent; }}
#RibbonTabs QPushButton:hover {{ background: {t.surface_alt}; }}
#RibbonTabs QPushButton:checked {{ color: {t.accent}; border-bottom: 3px solid {t.accent}; font-weight: 600; }}
#RibbonTabs QPushButton#FileTab {{ color: {t.accent_text}; background: {t.accent}; font-weight: 600;
    border-radius: 3px; margin: 4px 6px 4px 6px; padding: 3px 14px; border-bottom: none; }}
#RibbonTabs QPushButton#FileTab:hover {{ background: {BRAND_DARK}; }}
#RibbonBody {{ background: {t.surface}; border-bottom: 1px solid {t.border}; }}
RibbonGroup {{ background: transparent; }}
#RibbonGroupTitle {{ color: {t.text_muted}; font-size: 8pt; }}
#RibbonSeparator {{ background: {t.border}; }}
RibbonGroup QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 4px; padding: 2px; }}
RibbonGroup QToolButton:hover {{ background: {t.surface_alt}; border-color: {t.border}; }}
RibbonGroup QToolButton:pressed, RibbonGroup QToolButton:checked {{ background: {t.accent_soft};
    border-color: {t.accent}; }}
RibbonGroup QToolButton::menu-indicator {{ image: none; width: 0; }}
RibbonGroup QToolButton[popupMode="1"] {{ padding-right: 12px; }}
RibbonGroup QToolButton::menu-button {{ background: transparent; border: none; border-left: 1px solid transparent;
    width: 12px; }}
RibbonGroup QToolButton::menu-button:hover {{ border-left-color: {t.border}; }}
RibbonGroup QToolButton::menu-arrow {{ image: url("{chevron}"); width: 9px; height: 9px; }}
RibbonGroup QComboBox {{ min-height: 22px; }}

/* ---------- formula bar ---------- */
#FormulaBar {{ background: {t.surface}; border-bottom: 1px solid {t.border}; }}
#NameBox {{ border: 1px solid {t.border}; border-radius: 3px; padding: 2px 6px; background: {t.surface}; }}
#FormulaEdit {{ border: 1px solid {t.border}; border-radius: 3px; padding: 2px 6px; background: {t.surface};
    font-family: Consolas, "DejaVu Sans Mono", monospace; }}
#FormulaBar QToolButton {{ border: none; border-radius: 3px; padding: 2px; }}
#FormulaBar QToolButton:hover {{ background: {t.surface_alt}; }}

/* ---------- sheet tabs & status bar ---------- */
#SheetBar {{ background: {t.window}; border-top: 1px solid {t.border}; }}
#SheetBar QToolButton {{ border: none; border-radius: 3px; padding: 2px; }}
#SheetBar QToolButton:hover {{ background: {t.surface_alt}; }}
QTabBar#SheetTabs::tab {{ background: transparent; color: {t.text_muted}; padding: 4px 16px; margin-right: 1px;
    border: 1px solid transparent; border-top: none; }}
QTabBar#SheetTabs::tab:hover {{ background: {t.surface_alt}; color: {t.text}; }}
QTabBar#SheetTabs::tab:selected {{ background: {t.surface}; color: {t.accent}; font-weight: 600;
    border-color: {t.border}; border-bottom: 2px solid {t.accent}; }}
QStatusBar {{ background: {t.window}; color: {t.text_muted}; border-top: 1px solid {t.border}; }}
QStatusBar QLabel {{ color: {t.text_muted}; padding: 0 6px; }}
QStatusBar::item {{ border: none; }}

/* ---------- common controls ---------- */
QPushButton {{ background: {t.surface}; border: 1px solid {t.border_strong}; border-radius: 4px; padding: 5px 14px; }}
QPushButton:hover {{ background: {t.surface_alt}; }}
QPushButton:pressed {{ background: {t.accent_soft}; }}
QPushButton:disabled {{ color: {t.text_muted}; border-color: {t.border}; }}
QPushButton[primary="true"] {{ background: {t.accent}; color: {t.accent_text}; border-color: {t.accent}; font-weight: 600; }}
QPushButton[primary="true"]:hover {{ background: {BRAND_DARK if not t.dark else '#1C9C7C'}; }}
QPushButton[primary="true"]:disabled {{ background: {t.border}; border-color: {t.border}; color: {t.text_muted}; }}
QPushButton[danger="true"] {{ color: {t.danger}; }}
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {{ background: {t.surface};
    border: 1px solid {t.border_strong}; border-radius: 3px; padding: 3px 5px; selection-background-color: {t.accent};
    selection-color: {t.accent_text}; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus, QComboBox:focus {{ border-color: {t.accent}; }}
QComboBox QAbstractItemView {{ background: {t.surface}; border: 1px solid {t.border}; selection-background-color: {t.accent_soft};
    selection-color: {t.text}; }}
QListWidget, QTreeWidget, QTableWidget {{ background: {t.surface}; border: 1px solid {t.border}; border-radius: 3px; }}
QListWidget::item:selected, QTreeWidget::item:selected {{ background: {t.accent_soft}; color: {t.text}; }}
QGroupBox {{ border: 1px solid {t.border}; border-radius: 6px; margin-top: 14px; padding: 10px 8px 8px 8px;
    background: {t.surface}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {t.text}; font-weight: 600; }}
QMenu {{ background: {t.surface}; border: 1px solid {t.border}; padding: 4px; }}
QMenu::item {{ padding: 5px 24px 5px 24px; border-radius: 3px; }}
QMenu::item:selected {{ background: {t.accent_soft}; color: {t.text}; }}
QMenu::item:disabled {{ color: {t.text_muted}; }}
QMenu::separator {{ height: 1px; background: {t.border}; margin: 4px 6px; }}
QScrollBar:vertical {{ background: {t.window}; width: 14px; margin: 0; }}
QScrollBar:horizontal {{ background: {t.window}; height: 14px; margin: 0; }}
QScrollBar::handle {{ background: {t.border_strong}; border-radius: 4px; min-height: 24px; min-width: 24px; margin: 3px; }}
QScrollBar::handle:hover {{ background: {t.text_muted}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QProgressBar {{ border: 1px solid {t.border}; border-radius: 3px; background: {t.surface_alt}; text-align: center; }}
QProgressBar::chunk {{ background: {t.accent}; border-radius: 2px; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 14px; height: 14px; }}

/* ---------- settings ---------- */
#SettingsNav {{ background: {t.window}; border: none; border-right: 1px solid {t.border}; padding-top: 8px; }}
#SettingsNav::item {{ padding: 8px 14px; border-radius: 4px; margin: 1px 6px; }}
#SettingsNav::item:selected {{ background: {t.accent_soft}; color: {t.accent}; font-weight: 600; }}
#PageTitle {{ font-size: 15pt; font-weight: 600; }}
#Muted {{ color: {t.text_muted}; }}
#Card {{ background: {t.surface}; border: 1px solid {t.border}; border-radius: 8px; }}
#StatusPill[status="installed"] {{ color: {t.success}; font-weight: 600; }}
#StatusPill[status="invalid"] {{ color: {t.danger}; font-weight: 600; }}
#StatusPill[status="missing"] {{ color: {t.text_muted}; font-weight: 600; }}
#Banner {{ background: {t.accent_soft}; border: 1px solid {t.border}; border-radius: 6px; }}
#WarningBanner {{ background: {'#3A2F1A' if t.dark else '#FFF6E0'}; border: 1px solid {t.warning}; border-radius: 6px; padding: 8px 10px; }}

/* ---------- AI panel ---------- */
#AIPanel {{ background: {t.surface}; border-left: 1px solid {t.border}; }}
#AIHeader {{ border-bottom: 1px solid {t.border}; }}
#ChatView {{ background: {t.window}; border: none; }}
#BubbleUser {{ background: {t.accent}; color: {t.accent_text}; border-radius: 10px; }}
#BubbleAssistant {{ background: {t.surface}; border: 1px solid {t.border}; border-radius: 10px; }}
#BubbleError {{ background: {'#3A1E24' if t.dark else '#FDECEF'}; border: 1px solid {t.danger}; border-radius: 10px; }}

/* ---------- backstage (File) ---------- */
#Backstage {{ background: {t.surface}; }}
#BackstageNav {{ background: {t.accent if not t.dark else '#173B33'}; }}
#BackstageNav QPushButton {{ background: transparent; border: none; color: #FFFFFF; text-align: left;
    padding: 9px 22px; border-radius: 0; font-size: 10pt; }}
#BackstageNav QPushButton:hover {{ background: rgba(255,255,255,0.14); }}
#BackstageNav QPushButton:checked {{ background: rgba(255,255,255,0.22); font-weight: 600; }}
"""
