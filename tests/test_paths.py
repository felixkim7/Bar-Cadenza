import os
import sys

from bar_cadenza.ai.client import live_url
from bar_cadenza.app.main import RELEASE_SETTINGS, load_settings
from bar_cadenza.app.paths import resource_root


def test_resource_root_from_source_finds_bundled_files_regardless_of_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    root = resource_root()
    assert (root / "assets/fonts/NanumGothic-Regular.ttf").is_file()
    assert (root / "content/locales/ko.json").is_file()
    assert os.getcwd() != str(root)


def test_resource_root_uses_pyinstaller_bundle_when_frozen(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert resource_root() == tmp_path


def test_only_the_packaged_game_defaults_to_the_live_backend(tmp_path, monkeypatch):
    for name in (*RELEASE_SETTINGS, "BAR_CADENZA_AI_TOKEN"):
        monkeypatch.setenv(name, "")  # restored afterwards, whatever load_settings sets
        monkeypatch.delenv(name)
    load_settings(tmp_path)  # from source, no .env
    assert live_url(os.environ) is None
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    load_settings(tmp_path)
    assert live_url(os.environ) == RELEASE_SETTINGS["BAR_CADENZA_AI_URL"]
    assert "BAR_CADENZA_AI_TOKEN" not in os.environ
    monkeypatch.setenv("BAR_CADENZA_AI_MODE", "offline")  # set by hand: kept
    load_settings(tmp_path)
    assert live_url(os.environ) is None
