#!/usr/bin/env bash
# Build TABRIX on Linux or macOS (run from the repository root): bash packaging/build_unix.sh
set -euo pipefail
cd "$(dirname "$0")/.."
[ -d .venv ] || python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q
.venv/bin/pyinstaller packaging/tabrix.spec --noconfirm --clean
echo "Built dist/TABRIX/TABRIX"
