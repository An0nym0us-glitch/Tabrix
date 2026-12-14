from tabrix.core.config import Config
from tabrix.core.paths import ensure_layout, ensure_models_layout, resolve_models_dir, resolve_paths


def test_paths_and_empty_model_folders(tmp_path, monkeypatch):
    monkeypatch.setenv("TABRIX_HOME", str(tmp_path))
    paths = resolve_paths()
    ensure_layout(paths)
    models = resolve_models_dir(paths, None)
    assert ensure_models_layout(models) == []
    for edition in ("standard", "lite"):
        folder = tmp_path / "models" / edition
        assert folder.is_dir() and list(folder.iterdir()) == []  # created, and left empty
    assert resolve_models_dir(paths, "custom") == tmp_path / "custom"


def test_config_roundtrip(tmp_path):
    cfg = Config(tmp_path / "settings.json")
    assert cfg.get("appearance.theme") == "light"
    cfg.set("appearance.theme", "dark")
    cfg.add_recent_file("a.xlsx")
    cfg.save()
    again = Config(tmp_path / "settings.json")
    assert again.get("appearance.theme") == "dark"
    assert again.get("general.recent_files") == ["a.xlsx"]
    assert again.get("ai.active_edition") == "lite"  # defaults merged in


def test_corrupt_config_falls_back(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text("{not json")
    assert Config(p).get("appearance.theme") == "light"
