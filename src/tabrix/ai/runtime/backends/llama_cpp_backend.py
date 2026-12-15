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

PER_MESSAGE_TOKENS = 8      # chat-template overhead per message (role markers, separators)
TRUNCATED_NOTE = "\n[Worksheet excerpt shortened to fit the model's context window.]"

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
        messages, max_tokens = self.fit_to_context(
            [{"role": m.role, "content": m.content} for m in request.messages], request.max_new_tokens)
        stream = self._llm.create_chat_completion(
            messages=messages, temperature=request.temperature, top_p=request.top_p, max_tokens=max_tokens,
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

    # ------------------------------------------------------------------ context window
    def _tokens(self, text: str) -> int:
        try:
            return len(self._llm.tokenize(text.encode("utf-8"), add_bos=False, special=True))
        except Exception:
            return len(text) // 3 + 1   # conservative estimate if the tokenizer is unavailable

    def fit_to_context(self, messages: list[dict], max_new_tokens: int) -> tuple[list[dict], int]:
        """Keep the prompt inside the model's context window.

        Drops the oldest conversation turns first, then shortens the end of the
        system message (where the worksheet excerpt is), and finally limits the
        reply length. The system message and the latest user message are kept.
        """
        try:
            n_ctx = int(self._llm.n_ctx())
        except Exception:
            return messages, max_new_tokens
        reply = max(64, min(max_new_tokens, n_ctx // 4))
        budget = n_ctx - reply - 8
        msgs = [dict(m) for m in messages]
        cost = [self._tokens(m["content"]) + PER_MESSAGE_TOKENS for m in msgs]
        while sum(cost) > budget and len(msgs) > 2:
            del msgs[1], cost[1]         # oldest turn after the system message
        over = sum(cost) - budget
        if over > 0 and msgs and msgs[0]["role"] == "system":
            text = msgs[0]["content"]
            keep = max(0, len(text) - over * 4 - 64)
            while keep > 0 and self._tokens(text[:keep]) + PER_MESSAGE_TOKENS + sum(cost[1:]) > budget:
                keep = int(keep * 0.85)
            msgs[0]["content"] = text[:keep] + TRUNCATED_NOTE
            cost[0] = self._tokens(msgs[0]["content"]) + PER_MESSAGE_TOKENS
        used = sum(cost)
        if used + 8 >= n_ctx:
            raise RuntimeError_("Your message is too long for this model's context window "
                                f"({n_ctx} tokens). Please shorten it.")
        return msgs, max(1, min(max_new_tokens, n_ctx - used - 8))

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
