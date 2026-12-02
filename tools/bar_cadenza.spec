# PyInstaller spec for the Windows game (T046; replaces T005's probe).
# Build from the repo root:  uv run pyinstaller --noconfirm --clean tools/bar_cadenza.spec
# Output: dist/BarCadenza/ (one-folder build: ship the whole folder; build/ and dist/ are
# gitignored). Only what is listed here is bundled: no .env, prompts, backend, saves or docs.
import shutil
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent

a = Analysis(
    [str(ROOT / "src/bar_cadenza/__main__.py")],
    pathex=[str(ROOT / "src")],
    datas=[
        (str(ROOT / "assets"), "assets"),  # art, sound, fonts with their OFL licenses
        (str(ROOT / "content/catalog"), "content/catalog"),
        (str(ROOT / "content/characters"), "content/characters"),
        (str(ROOT / "content/locales"), "content/locales"),
        *copy_metadata("keyring"),  # keyring finds its backends by their entry points
    ],
    hiddenimports=collect_submodules("keyring.backends"),
    excludes=["tkinter"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name="BarCadenza", console=False, icon="NONE"
)
coll = COLLECT(exe, a.binaries, a.datas, name="BarCadenza")
shutil.copy(ROOT / "tools/PLAYER_GUIDE.txt", Path(DISTPATH) / "BarCadenza" / "README.txt")
