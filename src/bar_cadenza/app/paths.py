"""Where bundled resources and per-user data live, from source or a PyInstaller build."""

import sys
from pathlib import Path

from platformdirs import user_data_path

APP_NAME = "BarCadenza"
CONTENT_DIRS = ("content/catalog", "content/characters")  # every *.json file is content


def resource_root() -> Path:
    """Read-only bundled files (assets/, content/): the PyInstaller bundle directory when
    frozen, otherwise the repository root. Never the current working directory."""
    bundle = getattr(sys, "_MEIPASS", None)
    return Path(bundle) if bundle else Path(__file__).resolve().parents[3]


def user_data_dir() -> Path:
    """Per-user writable directory for saves and logs (Windows: %LOCALAPPDATA%\\BarCadenza)."""
    path = user_data_path(APP_NAME, appauthor=False)
    path.mkdir(parents=True, exist_ok=True)
    return path


def content_files(root: Path) -> dict[str, bytes]:
    """Every authored content file under `root`, by its relative name, for
    `domain.catalogue.build_catalogue`; a new file is picked up without code changes. Shared
    by the game and the backend (D036), so no pygame here."""
    paths = [p for folder in CONTENT_DIRS for p in sorted((root / folder).glob("*.json"))]
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in paths}
