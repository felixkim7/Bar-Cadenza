# Developer information

Moved from the repository's README.md on 2026-12-02, when that became the guide to playing and sharing the game. Paths in the text are from the repository root.

## Run from source
Windows, Python 3.14 and [uv](https://docs.astral.sh/uv/) (docs/SETUP_WINDOWS.md):
```powershell
uv sync --locked
uv run python -m bar_cadenza
uv run pytest
```
It plays offline unless `.env` says otherwise (copy `.env.example`; docs/RENDER_SETUP.md).

## Build the Windows package
```powershell
uv run pyinstaller --noconfirm --clean tools/bar_cadenza.spec
```
Output: `dist/BarCadenza/` (ship the whole folder; `build/`, `dist/` and zips are gitignored). Rebuild after any change to `src/`, `assets/` or `content/`. PyInstaller builds for the system it runs on, so a macOS build needs a Mac. Checks and testers' codes: docs/RELEASE_PLAN.md.

## Map
| Area | Location |
|---|---|
| Design, requirements and decisions | `docs/` ([DECISIONS.md](DECISIONS.md), [STATUS.md](STATUS.md)) |
| Tasks and their evidence | `docs/tasks/` |
| The game | `src/bar_cadenza/` |
| The AI backend (Render) | `backend/` |
| Authored content, AI prompts | `content/`, `prompts/` |
| Art, sound and fonts | `assets/` |
| Reference images (never shipped) | `references/art/` |
| Build spec and utilities | `tools/` |
| Tests | `tests/`, `backend/tests/` |

## The starter pack's README (2026-11-26, kept for reference)
Version 1.0 / 2026-11-26. A development handoff for the complete narrative bartending game, with staged playable milestones.

**This pack contains instructions, specifications, tasks, references, and a minimal Python package scaffold. It does not contain a playable game or finished production assets.** No implementation task is marked done.

### Start here
1. Extract this whole folder, including `.claude/`, to a new local Windows project folder (for example `C:\Projects\BarCadenza`).
2. Read [START_HERE.md](../START_HERE.md).
3. Open the folder in VS Code and start Claude Code from this project root.
4. Paste the first-session prompt from [docs/CLAUDE_WORKFLOW.md](CLAUDE_WORKFLOW.md).
5. Begin T001; follow [the task index](tasks/INDEX.md).

### What is included
- `CLAUDE.md` and focused `.claude/rules/` instructions.
- Game design, requirements, architecture, data models, AI, localization, scoring, economy, art and asset specifications.
- Task files with dependencies, checks, and evidence fields; a machine-readable task catalogue and a readable index.
- Three supplied visual references, copied without image modification and clearly marked reference-only.
- Python project configuration and a diagnostic entry point. Dependency resolution belongs to T001; no fabricated lockfile is included.
- A standard-library pack checker for task links, dependency order, requirement coverage, example records, and localized string keys.

### Confirmed direction
Windows; pygame-ce; Korean/English chosen for a new game; free typing; continuous time; a large data-driven cocktail catalogue; a broad cast; conversations before/during/after preparation; conversation-sensitive results; progression and unlocks; one AI provider initially; personal/course use first.

### What remains open
Submission requirements (deadline is 2026-12-02, D041), first AI provider/model/budget, detailed score/economy tuning, runtime portrait generation commitment, and final asset dimensions/colors. See [DECISIONS.md](DECISIONS.md). These do not block offline foundational work.

### Map
| Area | Location |
|---|---|
| Product and implementation documents | `docs/` |
| Ordered tasks | `docs/tasks/` |
| Game source scaffold | `src/bar_cadenza/` |
| Authored content and example contracts | `content/` |
| AI prompt specifications | `prompts/` |
| Production-asset slots | `assets/` |
| Supplied reference images | `references/art/` |
| Validation and development utilities | `tools/` |
| Future meaningful tests | `tests/` |

### Validation boundary
See `PACK_VALIDATION.md` for checks performed on this starter. The included checker verifies handoff integrity, not game correctness. Windows GUI, IME, audio, real APIs, and packaging must be verified during development.
