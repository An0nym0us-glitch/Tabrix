#!/usr/bin/env bash
# Build TABRIX on Linux or macOS (run from the repository root): bash packaging/build_unix.sh
set -euo pipefail
cd "$(dirname "$0")/.."
[ -d .venv ] || python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
# Optional local AI runtime (llama.cpp, CPU build); the app builds without it too.
.venv/bin/python -m pip install --only-binary llama-cpp-python llama-cpp-python \
    --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu \
    || echo "llama-cpp-python could not be installed; building without the AI runtime."
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q
.venv/bin/pyinstaller packaging/tabrix.spec --noconfirm --clean
echo "Built dist/TABRIX/TABRIX"
