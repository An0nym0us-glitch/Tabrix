"""llama.cpp inference runtime (GGUF model files), via the optional ``llama-cpp-python`` package.

Runtime id: ``llama-cpp``. Everything runs locally on this computer; nothing is
downloaded. If ``llama-cpp-python`` is not installed the runtime still registers
but reports itself as unavailable with an explanation, so the AI Models page can
tell the user exactly what is missing.

Manifest ``runtime_options`` understood by this runtime (all optional):

``model_file``   relative path of the ``.gguf`` file (default: first ``.gguf`` in ``files``)
``n_threads``    CPU threads (default: llama.cpp's choice)
``n_batch``      prompt batch size
``n_gpu_layers`` layers to offload to a GPU build of llama.cpp (default 0: CPU only)
``chat_format``  llama.cpp chat template name (default: the template stored in the GGUF file)
``use_mmap``     map the file instead of reading it into RAM (default true)
"""
from __future__ import annotations

import importlib
import logging
import time
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from ..base import (CancelToken, GenerationRequest, GenerationResult, InferenceBackend, LoadedModel, LoadOptions,
                    RuntimeError_)
from ..registry import register_backend

log = logging.getLogger(__name__)

INSTALL_HINT = ("Install it into the Python environment TABRIX runs from with "
                "'pip install llama-cpp-python', or use a TABRIX build that includes it.")


def _import_llama() -> Any:
    return importlib.import_module("llama_cpp")


def find_model_file(model_dir: Path, manifest: Any) -> Path:
    """Locate the GGUF file of a package, refusing paths that leave the package folder."""
    opts = getattr(manifest, "runtime_options", {}) or {}
    rel = opts.get("model_file")
    if rel is None:
        rel = next((f.path for f in getattr(manifest, "files", ()) if f.path.lower().endswith(".gguf")), None)
    if not rel or not isinstance(rel, str):
        raise RuntimeError_("This model package lists no .gguf file for the llama.cpp runtime.")
    p = PurePosixPath(rel)
    if p.is_absolute() or ".." in p.parts:
        raise RuntimeError_(f"Invalid model file path in manifest: {rel}")
    path = model_dir.joinpath(*p.parts)
    if not path.is_file():
        raise RuntimeError_(f"Model file not found: {rel}")
    with path.open("rb") as fh:
        if fh.read(4) != b"GGUF":
            raise RuntimeError_(f"{rel} is not a GGUF file.")
    return path


class LlamaCppModel(LoadedModel):
    def __init__(self, llm: Any, path: Path):
        self._llm = llm
        self.path = path

    def generate(self, request: GenerationRequest, on_token: Callable[[str], None],
                 cancel: CancelToken) -> GenerationResult:
        if self._llm is None:
            raise RuntimeError_("The model has been unloaded.")
        start = time.monotonic()
        pieces: list[str] = []
        finish = "stop"
        count = 0
        stream = self._llm.create_chat_completion(
            messages=[{"role": m.role, "content": m.content} for m in request.messages],
            temperature=request.temperature, top_p=request.top_p, max_tokens=request.max_new_tokens,
            stop=list(request.stop) or None, stream=True)
        try:
            for chunk in stream:
                if cancel.cancelled:
                    finish = "cancelled"
                    break
                choice = (chunk.get("choices") or [{}])[0]
                text = (choice.get("delta") or {}).get("content")
                if text:
                    count += 1
                    pieces.append(text)
                    on_token(text)
                if choice.get("finish_reason"):
                    finish = "length" if choice["finish_reason"] == "length" else "stop"
        finally:
            close = getattr(stream, "close", None)
            if callable(close):
                close()
        return GenerationResult("".join(pieces), finish, count, time.monotonic() - start)

    def unload(self) -> None:
        llm, self._llm = self._llm, None
        close = getattr(llm, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                log.exception("llama.cpp close failed")


@register_backend
class LlamaCppBackend(InferenceBackend):
    id = "llama-cpp"
    display_name = "llama.cpp (GGUF)"
    version = "1.0"

    @classmethod
    def availability(cls) -> tuple[bool, str]:
        try:
            mod = _import_llama()
        except Exception as exc:  # ImportError, or a broken native library
            return False, f"The llama.cpp runtime is not installed ({exc.__class__.__name__}). {INSTALL_HINT}"
        ver = getattr(mod, "__version__", "?")
        return True, f"llama.cpp runtime ready (llama-cpp-python {ver}, runs on this computer)"

    def load(self, model_dir: Path, manifest: Any, options: LoadOptions) -> LoadedModel:
        ok, reason = self.availability()
        if not ok:
            raise RuntimeError_(reason)
        path = find_model_file(Path(model_dir), manifest)
        opts = dict(options.extra or {})
        kwargs: dict[str, Any] = {
            "model_path": str(path),
            "n_ctx": int(options.context_length or opts.get("n_ctx") or 4096),
            "n_gpu_layers": int(opts.get("n_gpu_layers", -1 if options.use_gpu else 0)),
            "use_mmap": bool(opts.get("use_mmap", True)),
            "verbose": False,
        }
        threads = options.threads or opts.get("n_threads")
        if threads:
            kwargs["n_threads"] = int(threads)
        if opts.get("n_batch"):
            kwargs["n_batch"] = int(opts["n_batch"])
        if opts.get("chat_format"):
            kwargs["chat_format"] = str(opts["chat_format"])
        log.info("Loading GGUF model %s (n_ctx=%s)", path.name, kwargs["n_ctx"])
        try:
            llm = _import_llama().Llama(**kwargs)
        except RuntimeError_:
            raise
        except Exception as exc:
            raise RuntimeError_(f"llama.cpp could not load {path.name}: {exc}") from exc
        return LlamaCppModel(llm, path)
