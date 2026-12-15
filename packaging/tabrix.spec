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

# The optional llama.cpp runtime (llama-cpp-python) is included when it is
# installed in the build environment; it is program code, not model weights.
extra_datas, extra_binaries, extra_hidden = [], [], []
try:
    from PyInstaller.utils.hooks import collect_all
    import llama_cpp  # noqa: F401
    extra_datas, extra_binaries, extra_hidden = collect_all("llama_cpp")
    print("TABRIX build: including the llama.cpp runtime")
except Exception:
    print("TABRIX build: llama-cpp-python not installed; the AI runtime will report itself unavailable")

a = Analysis(
    [str(ROOT / "run_tabrix.py")],
    pathex=[str(ROOT / "src")],
    datas=[(str(ROOT / "assets"), "assets")] + extra_datas,
    binaries=extra_binaries,
    hiddenimports=["tabrix.ai.runtime.backends", "tabrix.ai.runtime.backends.llama_cpp_backend"] + extra_hidden,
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
