# PyInstaller spec for TABRIX.  Build from the repository root:
#     pyinstaller packaging/tabrix.spec --noconfirm --clean
# Produces dist/TABRIX/ (a folder build: fast start-up, easy to zip or wrap in an installer).
#
# Model weights are NEVER bundled: the models/ folders are created empty by the
# application on first start.
import sys
from pathlib import Path

ROOT = Path(SPECPATH).parent
ICON = ROOT / "assets" / "branding" / ("tabrix.ico" if sys.platform.startswith("win") else "tabrix-256.png")

a = Analysis(
    [str(ROOT / "run_tabrix.py")],
    pathex=[str(ROOT / "src")],
    datas=[(str(ROOT / "assets"), "assets")],
    hiddenimports=["tabrix.ai.runtime.backends"],
    excludes=["tkinter", "PySide6.QtWebEngineCore", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.Qt3DCore",
              "PySide6.QtMultimedia", "PySide6.QtCharts", "PySide6.QtDataVisualization", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="TABRIX",
    console=False,
    icon=str(ICON),
)
coll = COLLECT(exe, a.binaries, a.datas, name="TABRIX")
