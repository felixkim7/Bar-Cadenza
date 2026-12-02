"""The Bar Cadenza AI backend (T025; D036, docs/RENDER_SETUP.md). It runs the game's own
dialogue code from src/bar_cadenza (the contract, the checks, the eligibility rules: one copy
for both sides), none of which needs pygame. Render checks out the whole repository, so that
code and the authored content are there beside backend/.
"""

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def load_catalogue():
    """The authored content the game ships, validated the same way."""
    from bar_cadenza.app.paths import content_files, resource_root
    from bar_cadenza.domain.catalogue import build_catalogue

    return build_catalogue(content_files(resource_root()))
