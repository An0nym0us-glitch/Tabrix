# TABRIX Model Package Format (v1) — DRAFT, needs approval

TABRIX never downloads, bundles or generates model weights. Users download a
model package from the official TABRIX website and import it in
**Settings → AI Models**, or copy it into the models folder manually.

This format is a proposal. It deliberately says nothing about the weight
format itself: that belongs to the *inference runtime* named in the manifest,
so the TABRIX team can choose (or change) the runtime later without changing
the application's model management.

## Package layout

A package is a folder containing a manifest and the files it lists:

```
tabrix-lite-1.0.0/
├── tabrix-model.json      ← manifest (required)
└── …model files…          ← any names/sub-folders, all listed in the manifest
```

It can be distributed as:

- a `.tabrixmodel` or `.zip` archive whose top level is either the files
  themselves or a single folder containing them; or
- an extracted folder.

## Installed location

```
<models dir>/
├── standard/<id>-<version>/   ← TABRIX Standard packages
└── lite/<id>-<version>/       ← TABRIX Lite packages
```

`<models dir>` defaults to `models/` next to the application (portable mode) or
`%LOCALAPPDATA%\TABRIX\models` (installed mode), and can be changed in
Settings. Both edition folders are created empty on first launch.

## Manifest: `tabrix-model.json`

```json
{
  "format": "tabrix-model",
  "format_version": 1,
  "id": "tabrix-lite",
  "name": "TABRIX Lite",
  "edition": "lite",
  "version": "1.0.0",
  "description": "Compact assistant model for computers with 4 GB RAM.",
  "publisher": "TABRIX",
  "license": "…",
  "parameters": "…",
  "quantization": "…",
  "context_length": 4096,
  "runtime": { "id": "<runtime-id>", "min_version": "1.0" },
  "runtime_options": { },
  "requirements": { "min_ram_mb": 4096, "min_app_version": "0.1.0", "cpu_only": true },
  "capabilities": ["formula_generation", "formula_explanation", "formula_debugging",
                   "sheet_qa", "sheet_actions", "chat"],
  "files": [
    { "path": "model/weights.bin", "size": 123456789,
      "sha256": "64 hex characters" }
  ]
}
```

| Field | Required | Meaning |
|---|---|---|
| `format`, `format_version` | yes | Always `"tabrix-model"` and `1` for this version. |
| `id` | yes | Lowercase id: letters, digits, `.`, `_`, `-` (max 64). |
| `name`, `version` | yes | Display name and version (`1.0.0`). |
| `edition` | yes | `standard` or `lite`. Must match the folder it is installed in. |
| `runtime.id` | yes | Inference runtime that can load the files. |
| `runtime.min_version` | no | Minimum runtime version. |
| `files[]` | yes | Every file in the package. `path` is relative (no `..`, no absolute paths). |
| `files[].size` | recommended | Bytes; checked on every scan (detects incomplete downloads). |
| `files[].sha256` | recommended | Checked on import (detects corrupted or tampered files). |
| `requirements.min_ram_mb` | no | Shown as a warning when the computer has less memory. |
| `requirements.min_app_version` | no | Oldest TABRIX that can use the model. |
| `requirements.cpu_only` | no | Declares CPU inference support (expected for Lite). |
| `runtime_options` | no | Passed to the runtime unchanged. |
| `context_length`, `capabilities`, `parameters`, `quantization`, `description`, `publisher`, `license` | no | Informational, shown in Settings. |

## Status shown to the user

- **Installed** — manifest valid, all files present with correct sizes.
  The model can be *used* only if its runtime is available in this build
  (shown under "Compatibility").
- **Not Installed** — the edition folder is empty.
- **Invalid** — with the exact reason (missing manifest, missing file, wrong
  size, failed checksum, wrong edition folder, loose files…).

## Inference runtimes

A runtime implements `tabrix.ai.runtime.base.InferenceBackend`
(`load()` → `LoadedModel.generate()` with streaming and cancellation) and is
registered either as a module in `tabrix/ai/runtime/backends/` or via the
Python entry-point group `tabrix.inference_backends`.
If a model's runtime is missing, the assistant says inference is unavailable
even when a valid model is installed. Nothing is simulated.

### `llama-cpp` — the included runtime (GGUF)

TABRIX includes one runtime adapter: **llama.cpp**, which runs quantised
**GGUF** model files on the CPU, entirely on the user's computer. It uses the
optional Python package `llama-cpp-python`:

- The Windows build made by `packaging/build_windows.ps1` (and the GitHub
  Actions build) includes it when it can be installed.
- When running from source: `pip install llama-cpp-python` (or
  `pip install -e .[ai]`). Without it, Settings → AI Models →
  Compatibility explains that the runtime is not installed.

Suggested sizes (any GGUF chat model with an embedded chat template works;
the TABRIX team picks and publishes the official ones):

| Edition | Model size | Quantisation | RAM in use |
|---|---|---|---|
| Lite | 1–3 B parameters | Q4_K_M | ~1–2.5 GB |
| Standard | 7–8 B parameters | Q4_K_M | ~5–6 GB |

Example manifest for a Lite package (`model.gguf` next to the manifest):

```json
{
  "format": "tabrix-model", "format_version": 1,
  "id": "tabrix-lite", "name": "TABRIX Lite", "edition": "lite", "version": "1.0.0",
  "context_length": 4096,
  "runtime": { "id": "llama-cpp", "min_version": "1.0" },
  "runtime_options": { "model_file": "model.gguf" },
  "requirements": { "min_ram_mb": 4096, "cpu_only": true },
  "files": [ { "path": "model.gguf", "size": 0, "sha256": "…" } ]
}
```

`runtime_options` understood by `llama-cpp` (all optional): `model_file`
(default: the first `.gguf` in `files`), `n_threads`, `n_batch`,
`n_gpu_layers` (default 0 = CPU only), `chat_format` (default: the template
stored in the GGUF file), `use_mmap` (default true). The file must start with
the GGUF signature; anything else is refused with a clear message.
