"""Tests for model management and the assistant service.

Packages here are tiny synthetic fixtures written to a temporary directory;
the stub backend exists only in this test module and is never shipped.
"""
import hashlib
import json
import zipfile

import pytest

from tabrix.ai import actions as A
from tabrix.ai.assistant import AssistantService, AssistantState, AssistantUnavailable, Task
from tabrix.ai.context import build_context
from tabrix.ai.manifest import ManifestError, parse_manifest
from tabrix.ai.model_manager import NO_MODEL_MESSAGE, ModelImportError, ModelManager, ModelStatus
from tabrix.ai.runtime import CancelToken, GenerationResult, InferenceBackend, LoadedModel
from tabrix.ai.runtime.registry import available_backends, register_backend, unregister_backend
from tabrix.engine.address import CellRange
from tabrix.engine.document import Document


def make_package(root, edition="lite", runtime="test-runtime", payload=b"0123456789", mid="tabrix-lite",
                 version="1.0.0", sha=True, size=None):
    root.mkdir(parents=True, exist_ok=True)
    (root / "weights.bin").write_bytes(payload)
    manifest = {
        "format": "tabrix-model", "format_version": 1, "id": mid, "name": f"TABRIX {edition.title()}",
        "edition": edition, "version": version, "runtime": {"id": runtime},
        "files": [{"path": "weights.bin", "size": len(payload) if size is None else size,
                   **({"sha256": hashlib.sha256(payload).hexdigest()} if sha else {})}],
        "requirements": {"min_ram_mb": 1, "cpu_only": True}, "context_length": 2048,
    }
    (root / "tabrix-model.json").write_text(json.dumps(manifest))
    return root


@pytest.fixture
def manager(tmp_path):
    m = ModelManager(tmp_path / "models")
    assert m.ensure_layout() == []
    return m


def test_only_llama_cpp_runtime_is_bundled():
    assert sorted(b.id for b in available_backends() if b.id != "test-runtime") == ["llama-cpp"]


def test_empty_folders_report_not_installed(manager):
    assert manager.scan() == []
    assert manager.edition_status("lite") is ModelStatus.NOT_INSTALLED
    assert manager.edition_status("standard") is ModelStatus.NOT_INSTALLED


def test_manifest_validation_lists_problems():
    with pytest.raises(ManifestError) as e:
        parse_manifest({"format": "tabrix-model", "format_version": 9, "id": "Bad ID", "edition": "huge",
                        "files": [{"path": "../evil.bin"}]})
    text = " ".join(e.value.problems)
    for fragment in ("format_version", "'id'", "edition", "runtime.id", "relative path"):
        assert fragment in text


def test_detects_manual_install_and_problems(manager, tmp_path):
    make_package(manager.models_dir / "lite" / "good")
    make_package(manager.models_dir / "lite" / "truncated", size=999)
    make_package(manager.models_dir / "lite" / "wrong-folder", edition="standard")
    (manager.models_dir / "lite" / "loose.gguf").write_bytes(b"x")
    (manager.models_dir / "standard" / "no-manifest").mkdir()
    items = {m.folder.name: m for m in manager.scan()}
    assert items["good"].status is ModelStatus.INSTALLED
    assert not items["good"].usable  # runtime 'test-runtime' is not available
    assert "not included" in items["good"].compatibility.runtime_message
    assert items["truncated"].status is ModelStatus.INVALID and "wrong size" in items["truncated"].problems[0]
    assert items["wrong-folder"].status is ModelStatus.INVALID
    assert items["loose.gguf"].status is ModelStatus.INVALID
    assert items["no-manifest"].status is ModelStatus.INVALID
    assert manager.edition_status("lite") is ModelStatus.INSTALLED
    assert manager.edition_status("standard") is ModelStatus.INVALID


def test_import_folder_archive_and_remove(manager, tmp_path):
    src = make_package(tmp_path / "download" / "pkg", edition="standard", mid="tabrix-std")
    model = manager.import_model(src)
    assert model.status is ModelStatus.INSTALLED and model.folder.parent.name == "standard"
    with pytest.raises(ModelImportError, match="already installed"):
        manager.import_model(src)
    # archive with a single top-level folder
    arc = tmp_path / "lite.tabrixmodel"
    pkg = make_package(tmp_path / "download" / "lite-pkg")
    with zipfile.ZipFile(arc, "w") as zf:
        for f in pkg.iterdir():
            zf.write(f, f"lite-pkg/{f.name}")
    lite = manager.import_model(arc)
    assert lite.edition == "lite" and (lite.folder / "weights.bin").read_bytes() == b"0123456789"
    assert not any(p.name.startswith(".importing") for p in (manager.models_dir / "lite").iterdir())
    manager.remove_model(lite)
    assert not lite.folder.exists() and (manager.models_dir / "lite").is_dir()


def test_import_rejects_bad_checksum_and_cleans_up(manager, tmp_path):
    src = make_package(tmp_path / "pkg")
    manifest = json.loads((src / "tabrix-model.json").read_text())
    manifest["files"][0]["sha256"] = "0" * 64
    (src / "tabrix-model.json").write_text(json.dumps(manifest))
    with pytest.raises(ModelImportError, match="checksum"):
        manager.import_model(src)
    assert list((manager.models_dir / "lite").iterdir()) == []
    with pytest.raises(ModelImportError, match="not a valid"):
        manager.import_model(tmp_path / "pkg" / "weights.bin")


def test_remove_refuses_paths_outside(manager, tmp_path):
    from tabrix.ai.model_manager import InstalledModel
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    with pytest.raises(ModelImportError):
        manager.remove_model(InstalledModel(outside, "lite", ModelStatus.INVALID))
    assert outside.exists()


def _service(manager, edition="lite"):
    return AssistantService(manager, lambda: edition, lambda e: None, lambda: ["SUM", "IF"])


def test_assistant_unavailable_without_model(manager):
    svc = _service(manager)
    st = svc.status()
    assert st.state is AssistantState.NO_MODEL and st.message == NO_MODEL_MESSAGE
    with pytest.raises(AssistantUnavailable):
        svc.send(Task.CHAT, "hello", None, lambda t: None, CancelToken())
    assert svc.history == []


def test_assistant_runtime_missing(manager):
    make_package(manager.models_dir / "lite" / "pkg")
    manager.scan()
    st = _service(manager).status()
    assert st.state is AssistantState.RUNTIME_UNAVAILABLE and "cannot run" in st.message


class _StubLoaded(LoadedModel):
    def __init__(self):
        self.requests = []

    def generate(self, request, on_token, cancel):
        self.requests.append(request)
        on_token("ok")
        return GenerationResult("ok")

    def unload(self):
        pass


class _StubBackend(InferenceBackend):
    id = "test-runtime"
    display_name = "Test stub"
    version = "1.0"
    loaded = None

    def load(self, model_dir, manifest, options):
        _StubBackend.loaded = _StubLoaded()
        return _StubBackend.loaded


def test_assistant_plumbing_with_registered_backend(manager):
    register_backend(_StubBackend)
    try:
        make_package(manager.models_dir / "lite" / "pkg")
        manager.scan()
        svc = _service(manager)
        assert svc.status().state is AssistantState.NOT_LOADED
        tokens = []
        res = svc.send(Task.GENERATE_FORMULA, "sum column A", "Active sheet: Sheet1", tokens.append, CancelToken())
        assert res.text == "ok" and tokens == ["ok"] and svc.status().state is AssistantState.READY
        req = _StubBackend.loaded.requests[0]
        assert req.messages[0].role == "system" and "Active sheet: Sheet1" in req.messages[0].content
        assert "SUM, IF" in req.messages[0].content and req.messages[-1].content == "sum column A"
        assert [t.role for t in svc.history] == ["user", "assistant"]
        svc.clear()
        assert svc.history == []
    finally:
        unregister_backend("test-runtime")


def test_context_builder():
    doc = Document()
    s = doc.wb.sheets[0]
    doc.set_input(s, 0, 0, "Price")
    doc.set_input(s, 1, 0, "10")
    doc.set_input(s, 2, 0, "=A2*2")
    ctx = build_context(doc.wb, s, [CellRange(2, 0, 2, 0)], (2, 0))
    text = ctx.to_prompt_text()
    assert "Active cell: A3 = =A2*2" in text and "Active cell result: 20" in text
    assert "A1 | Price" in text and "A3 | 20 | =A2*2" in text


def test_actions_parse_validate_apply_and_undo():
    doc = Document()
    s = doc.wb.sheets[0]
    reply = ('Here you go.\n```tabrix-actions\n[{"action":"set_values","range":"A1","values":[["Qty"],[2],[3]]},'
             '{"action":"set_formula","cell":"A4","formula":"=SUM(A2:A3)"},'
             '{"action":"format","range":"A1","bold":true}]\n```')
    acts = A.extract_actions(reply)
    assert [a.kind for a in acts] == ["set_values", "set_formula", "format"]
    assert A.strip_action_blocks(reply) == "Here you go."
    A.apply_actions(doc, s, acts)
    assert s.value(3, 0) == 5 and s.get(0, 0).style.bold
    assert doc.undo.undo_label == "AI Assistant"
    doc.undo.undo()
    assert s.get(0, 0) is None and s.get(3, 0) is None
    for bad in ('[{"action":"rm -rf"}]', '[{"action":"set_formula","cell":"A1","formula":"=SUM("}]',
                '[{"action":"format","range":"A1:ZZZ999999","bold":true}]', "not json"):
        with pytest.raises(Exception):
            A.extract_actions(f"```tabrix-actions\n{bad}\n```")
