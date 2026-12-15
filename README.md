# TABRIX

**Spreadsheets. Simplified. Intelligent.**

TABRIX is a desktop spreadsheet application with an Excel-style ribbon interface, XLSX support,
light and dark themes, and an AI assistant designed to run **entirely on your computer**.
TABRIX works offline: it uses no online AI service, does not bundle model weights, and never
downloads models on its own.

![TABRIX](docs/screenshots/progress-100-light.png)

---

## Get the app

**Option 1 — download a ready-made Windows build.** Every push to this repository builds
`TABRIX.exe` on GitHub Actions (`.github/workflows/build-windows.yml`):

1. Open the repository on GitHub → **Actions** → **Build TABRIX for Windows**.
2. Click the newest run with a green tick.
3. Under **Artifacts**, download **TABRIX-windows** (you must be signed in to GitHub).
4. Unzip it anywhere you can write to (for example `Documents\TABRIX`) and run `TABRIX.exe`.
   Windows SmartScreen may warn because the build is not code-signed: choose *More info → Run anyway*.
   `TABRIX.exe --check-ai report.txt` writes which local AI runtimes the build can use.

**Option 2 — run from source** (any OS, below).

**Option 3 — build the `.exe` yourself** on Windows with `packaging\build_windows.ps1` (below).

## Build and run

Requirements: Python 3.10 or newer (Windows, macOS or Linux).

### Run from source

Windows (PowerShell):

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python run_tabrix.py
```

macOS / Linux:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python run_tabrix.py
```

Open a file directly: `python run_tabrix.py path\to\book.xlsx`.

To enable the local AI runtime when running from source, also install llama.cpp's Python
bindings (a prebuilt CPU wheel; no compiler needed):

```bash
pip install llama-cpp-python --only-binary llama-cpp-python --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu
```

### Run the tests

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

The UI tests run headless. On Linux without a display, set `QT_QPA_PLATFORM=offscreen`.

### Build a Windows executable

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
```

This creates a virtual environment, installs the llama.cpp runtime if a prebuilt wheel fits your
Python version, runs the tests and produces `dist\TABRIX\TABRIX.exe`, a folder build you can zip or
wrap in an installer. On Linux and macOS, use `bash packaging/build_unix.sh`.
The spec file is `packaging/tabrix.spec`. Model weights are never included in a build.

---

## Where TABRIX stores data

| Item | Location |
|---|---|
| Settings | `config/settings.json` |
| Logs | `data/logs/tabrix.log` |
| AI models | `models/standard/` and `models/lite/` (configurable in Settings → AI Models) |

TABRIX picks the base folder like this:

- **Portable mode** (the default when the application folder is writable): the folders above are
  next to the application.
- Otherwise, a per-user folder:
  - Windows: `%LOCALAPPDATA%\TABRIX`
  - macOS: `~/Library/Application Support/TABRIX`
  - Linux: `$XDG_DATA_HOME/tabrix`
- Setting the `TABRIX_HOME` environment variable overrides both.

No absolute paths are hard-coded.

---

## Project structure

```
TABRIX/
├── src/tabrix/
│   ├── app.py              bootstrap: paths, logging, config, model folders, main window
│   ├── core/               paths (portable / per-user), JSON config, logging
│   ├── engine/             spreadsheet engine — no Qt, no AI
│   │   ├── formula/        tokenizer, parser, evaluator, ~100 functions
│   │   ├── workbook.py     sheets, dependency graph, recalculation, circular references
│   │   ├── document.py     the single editing API (every change is undoable)
│   │   ├── commands.py     undo/redo
│   │   ├── numfmt.py       Excel number formats (numbers, %, dates, currency…)
│   │   ├── chart.py        chart model and data interpretation
│   │   ├── refs.py         reference rewriting (copy, insert/delete, rename)
│   │   └── clipboard.py, find.py, sortfilter.py, style.py, sheet.py, address.py
│   ├── fileio/             XLSX/XLSM (openpyxl), CSV/TSV, charts to and from XLSX
│   ├── ai/                 TABRIX AI — independent of the editor
│   │   ├── manifest.py     tabrix-model.json package manifest
│   │   ├── model_manager.py detect, validate, import, remove models
│   │   ├── runtime/        pluggable inference-backend interface + registry; llama.cpp (GGUF) adapter
│   │   ├── assistant.py    conversation service (never simulates replies)
│   │   ├── context.py      describes the active sheet to a model
│   │   └── actions.py      validated, confirmable spreadsheet actions proposed by a model
│   └── ui/                 PySide6 user interface
│       ├── main_window.py  window, title bar, file operations, sheet management
│       ├── grid/           virtualised, custom-painted worksheet grid
│       ├── ribbon/         ribbon framework, Home tab, other tabs
│       ├── commands.py     formatting/editing commands + context menus
│       ├── features.py     dialogs, data tools, view toggles, charts
│       ├── dialogs/        Find & Replace, Format Cells, Sort, Filter, Remove Duplicates, Insert Function
│       ├── charts.py       chart rendering and floating chart objects
│       ├── settings/       Settings window (General, Appearance, Spreadsheet, AI Models, About)
│       ├── ai_panel.py     TABRIX AI side panel
│       └── theme.py, icons.py, formula_bar.py, sheet_tabs.py, status_bar.py, workers.py
├── assets/                 icons (Lucide, ISC licence), logo
├── models/                 standard/ and lite/ — created empty on first start
├── config/                 settings.json (created on first start)
├── data/                   logs
├── docs/                   MODEL_PACKAGE_FORMAT.md, screenshots
├── packaging/              PyInstaller spec, build scripts
├── .github/workflows/      Windows build on GitHub Actions (downloadable TABRIX.exe)
├── tests/                  engine, file I/O, AI and headless UI tests
└── run_tabrix.py
```

The layers depend in one direction only: `ui → ai, fileio, engine`. The engine knows nothing about
Qt or AI. The AI layer reads the engine's data model and applies changes only through
`Document`, so its changes are undoable like any other edit.

---

## Implemented features

### Interface

- **Ribbon:** File menu; tabs Home, Insert, Page Layout, Formulas, Data, Review, View. It collapses
  with Ctrl+F1.
- **Formula bar:** Name Box with Go To, cancel/enter buttons, and fx (Insert Function).
- **Grid:** row and column headers; scrolling to 1,048,576 × 16,384; single, multi-range and
  whole-row/column selection; drag to resize rows and columns (double-click to auto-fit);
  fill handle; Ctrl+wheel zoom.
- **Sheet tabs:** add, rename, delete, duplicate, move (drag) and tab colour.
- **Status bar:** Average/Count/Sum, zoom slider, TABRIX AI indicator.
- **Right-click menus** for cells, row headers and column headers.
- **Themes:** Light, Dark and follow-system; icons re-tint per theme.

### Spreadsheet

- **Files:** New, Open, Save, Save As and recent files. Formats:

  | Format | Support |
  |---|---|
  | **XLSX** | read and write |
  | XLSM | read; saved as XLSX without macros |
  | CSV / TSV | read and write; Data → From Text/CSV imports into a new sheet |

  XLSX keeps values, formulas, cached results, fonts, fills, borders, alignment, number formats,
  column widths and row heights, hidden rows and columns, notes, merged ranges (preserved),
  gridlines, tab colours, autofilter and charts.
- **Editing:** in-cell and formula-bar editing, point-mode references, Ctrl+Enter fill,
  Fill Down/Right, AutoFill series, Clear (all, contents, formats, notes).
- **Formatting:** font, size, bold, italic, underline, strikethrough, font and fill colours, borders,
  horizontal and vertical alignment, wrap, indent. Format Painter. Format Cells dialog (Ctrl+1).
- **Number formats:** General, Number, Currency, Accounting, dates, times, Percentage, Fraction,
  Scientific, Text and custom Excel format codes; increase/decrease decimals.
- **Formulas:**
  - About 100 functions (math, statistical, logical, text, date and time, lookup including
    XLOOKUP, information).
  - Excel operator precedence, absolute and relative references, cross-sheet references.
  - Incremental recalculation; circular-reference detection.
  - Show Formulas (Ctrl+\`); Calculate Now (F9).
- **Copy/cut/paste:** within TABRIX and to/from other applications (tab-separated text).
  Paste Values, Formulas and Formatting.
- **Undo/redo** for every change, including structural changes, sorting, filtering and charts.
- **Worksheets:** add, rename, delete, duplicate and reorder; formulas referring to them are updated.
- **Rows and columns:** insert, delete, hide/unhide and resize; references are rewritten.
- **Find & Replace:** in the sheet or workbook, match case, whole cell, wildcards, Find All list.
- **Sort and filter:** quick sort A→Z/Z→A, multi-level Custom Sort, AutoFilter with value
  checklist and search, Clear and Reapply, Remove Duplicates.
- **Charts:** clustered column, clustered bar, line, area, pie and scatter.
  - Created from the selection.
  - Can be moved and resized; change type, title, data range, row/column orientation and legend.
  - Delete key removes a chart. Saved to and loaded from XLSX.
- **Notes:** add, edit and delete; hover tooltips; previous/next navigation.
- **Other:** Workbook Statistics; Go To (Ctrl+G).

### TABRIX AI (local)

- **Models:** a `models/` folder with `standard/` and `lite/` subfolders, created automatically and
  **empty**.
- **Settings → AI Models:**
  - model directory with Browse Folder, Open Model Folder and Use Default
  - Import Model (from a `.tabrixmodel`/`.zip` package or an extracted folder) with a preview,
    progress, cancel, checksum verification and safe staging
  - automatic detection of manually copied models
  - status per edition: Installed / Not Installed / Invalid, with reasons
  - model selection per edition, and which edition the assistant uses
  - installed model details and compatibility (runtime, app version, RAM)
  - Verify and Remove
  - the message *"No AI model installed. Download a compatible TABRIX model from our official
    website and import it here."*
- **AI panel:**
  - open/close with Ctrl+Shift+A, the ribbon button or the status bar
  - chat with streaming replies on a background thread, Stop, Send, Clear conversation
  - session history
  - selected-model indicator and a clear "not installed / cannot run" state
  - modes: Ask a question, Write a formula, Explain a formula, Fix a formula, Do it for me
  - optional sheet context (the active sheet, size-limited)
  - insert a suggested formula into the active cell
  - proposed sheet changes are listed and applied only after you click **Apply Changes**, as one
    undo step
- **Inference runtime:** **llama.cpp** for **GGUF** model files (runtime id `llama-cpp`), running
  on the CPU on your computer through the optional `llama-cpp-python` package. Without that
  package, Settings → AI Models → Compatibility says so and the assistant does not run.
  Details and an example manifest: `docs/MODEL_PACKAGE_FORMAT.md`.
- **Model loader:** modular. A runtime implements `InferenceBackend` and registers through the
  `tabrix.inference_backends` entry point (or a module in `tabrix/ai/runtime/backends/`). The
  manifest names its runtime, so other formats can be added without changing the rest of the app.

---

## Pending features and known limitations

| Area | Status |
|---|---|
| **Official TABRIX models** | None exist yet, and none are bundled or downloaded. The llama.cpp runtime was tested with the real library and a tiny randomly initialised GGUF file (import → load → streaming → cancel → unload); answer quality depends on the model you install. |
| Merged cells | Preserved when saving, but displayed unmerged. |
| Freeze panes, split view | Not implemented. |
| Printing, page setup, PDF export | Not implemented, so the Page Layout tab contains only working sheet/view options. |
| Named ranges, dynamic arrays, structured table references | Not implemented. Formulas using them show `#NAME?` unless the file has a saved value. |
| Conditional formatting, data validation, Excel tables, pivot tables, images, hyperlinks, protection, macros | Not implemented. Opening a file warns when content will not be kept. |
| Charts | Data must be on the chart's own sheet. No combo charts or axis formatting. Charts outside these limits are reported when opening a file. |
| Legacy `.xls`, `.ods` | Not supported; `.xls` shows a "save as .xlsx" message. |
| Installer | PyInstaller folder build only (no MSI/NSIS installer yet), not code-signed. GitHub Actions builds and tests it on Windows. |
| Spell check, threaded comments, multiple windows | Not implemented. |

---

## Decisions that need approval

1. **Technology stack:** Python + PySide6 (Qt) + openpyxl. Mature, cross-platform, few dependencies.
2. **Storage:** portable mode when the app folder is writable; otherwise the per-user folders listed
   above.
3. **Circular references** evaluate to 0 and are listed in the status bar, as in Excel.
4. **Model package format:** `docs/MODEL_PACKAGE_FORMAT.md` (DRAFT). A `tabrix-model.json`
   manifest describes edition, version, runtime id, files, sizes and SHA-256 checksums. Please
   confirm or adjust before models are published.
5. **Inference runtime — chosen: llama.cpp + GGUF** (you left this choice to me). Reasons: it runs
   offline on ordinary CPUs; 4-bit GGUF models fit the Lite target (a 1–3 B model needs roughly
   1–2.5 GB RAM) and the Standard target (7–8 B, roughly 5–6 GB); one file per model; MIT licence;
   prebuilt wheels for Windows. It is one plug-in (`backends/llama_cpp_backend.py`), so it can be
   replaced or joined by another runtime later.
6. **Licences:**
   - Qt for Python is LGPLv3. The folder build keeps Qt as separate libraries, which suits LGPL.
   - Icons are Lucide (ISC).
   - The TABRIX logo in `assets/branding` is an original placeholder mark. Replace it with the
     official one when it exists.

---

## Privacy

TABRIX does not connect to the internet. The AI assistant sends nothing anywhere: prompts and
worksheet data are processed only by a model installed on this computer.
