"""Tests for the llama.cpp runtime adapter.

``llama_cpp`` is replaced by a fake module that only exists inside these
tests; the "GGUF" files are a few bytes written to a temporary folder. No
real model or weights are involved, and nothing here ships with TABRIX.
"""
import json
import sys
import types

import pytest

from tabrix.ai.assistant import AssistantService, AssistantState, Task
from tabrix.ai.manifest import parse_manifest
from tabrix.ai.model_manager import ModelManager, check_compatibility
from tabrix.ai.runtime import CancelToken, ChatMessage, GenerationRequest, LoadOptions, RuntimeError_
from tabrix.ai.runtime.backends.llama_cpp_backend import (LlamaCppBackend, LlamaCppModel, TRUNCATED_NOTE,
                                                          find_model_file)
from tabrix.ai.runtime.registry import get_backend


class FakeLlama:
    instances = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.calls = []
        self.closed = False
        FakeLlama.instances.append(self)

    def create_chat_completion(self, **kwargs):
        self.calls.append(kwargs)
        pieces = ["=SUM(", "A1:A3", ")"]
        for i, p in enumerate(pieces):
            yield {"choices": [{"delta": {"content": p},
                                "finish_reason": "stop" if i == len(pieces) - 1 else None}]}

    def close(self):
        self.closed = True

    def n_ctx(self):
        return self.kwargs.get("n_ctx", 4096)

    def tokenize(self, data, add_bos=True, special=False):
        return list(range(len(data) // 4 + 1))


@pytest.fixture
def fake_llama(monkeypatch):
    mod = types.ModuleType("llama_cpp")
    mod.__version__ = "0.0-test"
    mod.Llama = FakeLlama
    FakeLlama.instances = []
    monkeypatch.setitem(sys.modules, "llama_cpp", mod)
    return mod


def gguf_package(root, edition="lite", **opts):
    root.mkdir(parents=True, exist_ok=True)
    data = b"GGUF" + b"\0" * 12
    (root / "model.gguf").write_bytes(data)
    manifest = {"format": "tabrix-model", "format_version": 1, "id": f"tabrix-{edition}", "name": "Test",
                "edition": edition, "version": "1.0.0", "runtime": {"id": "llama-cpp", "min_version": "1.0"},
                "files": [{"path": "model.gguf", "size": len(data)}], "context_length": 2048,
                "runtime_options": opts}
    (root / "tabrix-model.json").write_text(json.dumps(manifest))
    return root, parse_manifest(manifest)


def test_registered_and_reports_missing_library(monkeypatch):
    assert get_backend("llama-cpp") is LlamaCppBackend
    monkeypatch.setitem(sys.modules, "llama_cpp", None)  # makes the import fail
    ok, reason = LlamaCppBackend.availability()
    assert not ok and "pip install llama-cpp-python" in reason


def test_available_with_library(fake_llama, tmp_path):
    ok, reason = LlamaCppBackend.availability()
    assert ok and "0.0-test" in reason
    _, manifest = gguf_package(tmp_path / "pkg")
    assert check_compatibility(manifest).runtime_available


def test_model_file_checks(tmp_path):
    folder, manifest = gguf_package(tmp_path / "pkg")
    assert find_model_file(folder, manifest) == folder / "model.gguf"
    (folder / "model.gguf").write_bytes(b"NOPE")
    with pytest.raises(RuntimeError_, match="not a GGUF"):
        find_model_file(folder, manifest)
    _, bad = gguf_package(tmp_path / "pkg2", model_file="../outside.gguf")
    with pytest.raises(RuntimeError_, match="Invalid"):
        find_model_file(tmp_path / "pkg2", bad)


def test_load_generate_stream_cancel_unload(fake_llama, tmp_path):
    folder, manifest = gguf_package(tmp_path / "pkg", n_threads=2)
    model = LlamaCppBackend().load(folder, manifest, LoadOptions(context_length=2048,
                                                                 extra=dict(manifest.runtime_options)))
    llm = FakeLlama.instances[-1]
    assert llm.kwargs["n_ctx"] == 2048 and llm.kwargs["n_threads"] == 2 and llm.kwargs["n_gpu_layers"] == 0
    req = GenerationRequest([ChatMessage("system", "s"), ChatMessage("user", "u")], max_new_tokens=64, stop=["</s>"])
    tokens = []
    res = model.generate(req, tokens.append, CancelToken())
    assert res.text == "=SUM(A1:A3)" and tokens == ["=SUM(", "A1:A3", ")"] and res.finish_reason == "stop"
    call = llm.calls[-1]
    assert call["max_tokens"] == 64 and call["stream"] and call["messages"][1] == {"role": "user", "content": "u"}

    cancel = CancelToken()

    def stop_after_first(t):
        tokens.append(t)
        cancel.cancel()
    res = model.generate(req, stop_after_first, cancel)
    assert res.finish_reason == "cancelled" and res.text == "=SUM("

    model.unload()
    assert llm.closed
    with pytest.raises(RuntimeError_):
        model.generate(req, tokens.append, CancelToken())


def test_assistant_end_to_end(fake_llama, tmp_path):
    mgr = ModelManager(tmp_path / "models")
    mgr.ensure_layout()
    gguf_package(mgr.models_dir / "lite" / "pkg")
    mgr.scan()
    svc = AssistantService(mgr, lambda: "lite", lambda e: None, lambda: ["SUM"])
    assert svc.status().can_send
    tokens = []
    res = svc.send(Task.GENERATE_FORMULA, "total of A1:A3", "Active sheet: Sheet1", tokens.append, CancelToken())
    assert res.text == "=SUM(A1:A3)" and svc.status().state is AssistantState.READY
    svc.unload()
    assert FakeLlama.instances[-1].closed


def test_prompt_is_fitted_to_the_context_window(tmp_path):
    model = LlamaCppModel(FakeLlama(n_ctx=256), tmp_path / "m.gguf")
    msgs = [{"role": "system", "content": "Rules. " + "Sheet row | 1 | 2\n" * 200}]
    for i in range(6):
        msgs += [{"role": "user", "content": f"question {i} " * 20},
                 {"role": "assistant", "content": f"answer {i} " * 20}]
    msgs.append({"role": "user", "content": "latest question"})
    fitted, max_tokens = model.fit_to_context(msgs, 512)
    assert fitted[0]["content"].startswith("Rules.") and fitted[0]["content"].endswith(TRUNCATED_NOTE)
    assert fitted[-1]["content"] == "latest question" and len(fitted) < len(msgs)
    used = sum(model._tokens(m["content"]) + 8 for m in fitted)
    assert used + max_tokens <= 256 and max_tokens >= 1

    small = [{"role": "system", "content": "s"}, {"role": "user", "content": "hi"}]
    assert model.fit_to_context(small, 64) == (small, 64)
    with pytest.raises(RuntimeError_, match="too long"):
        model.fit_to_context([{"role": "user", "content": "x" * 4000}], 64)
