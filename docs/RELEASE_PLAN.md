# Release and submission

The user targets the whole game by the deadline, 2026-12-07 (D043). Any submission format will do (D042): the Windows package, zipped. Preserve playable checkpoints throughout. Partial submission is a fallback, not an excuse to reduce the goal.

## Personal/course build
Windows source plus a runnable packaged build if required by the course. Include launch instructions, controls, Korean/English selection, known limitations and an offline scenario. Real AI requires explicitly configured access; offline demo must not masquerade as live generation. Keep a reproducible lockfile and build recipe.

## Build and hand over (T046, B029)
1. Commit what the package should contain; the deployed backend must serve the same content (docs/RENDER_SETUP.md).
2. `uv sync --locked`, then `uv run pyinstaller --noconfirm --clean tools/bar_cadenza.spec`.
3. Run `dist/BarCadenza/BarCadenza.exe --seconds 4` from another folder; it opens and closes by itself.
4. Zip the whole `dist/BarCadenza` folder. Every rebuild replaces it; players' saves are outside it.
5. For live play, make one code per tester (docs/RENDER_SETUP.md section 7), send it apart from the zip, and check `/readyz` says `"ready": true, "mode": "live"`. Without a code the package plays by the guests' scripts.

The player's steps, controls and known limitations are tools/PLAYER_GUIDE.txt, shipped as README.txt. Target: Windows 10/11, x64, unsigned. A macOS build needs a Mac and is untested.

## Submission scenario
Start a new save, choose language, meet guest, talk, prepare/serve, continue after service, close shift, review results, unlock something, save/reload, and demonstrate return memory. Prepare both live and offline variants. Record a backup video only if useful/required; it does not replace testing the actual executable.

## Packaging checks
Resources resolve outside repository cwd; fonts/license files included; application writes only to user-data folder; missing device/network handled; no credentials/logs/saves included; Windows target architecture documented. Test the package on a machine/user account without the development environment where feasible.

## Later wider distribution
Keep provider and persistence adapters replaceable. Before public/Steam release, decide hosted AI versus user-supplied credentials, usage costs, account access, cloud saves, generated-content policy, licenses and distribution requirements using then-current official guidance. These are future decisions, not functionality promised by this starter. Do not add Steam SDK, payments or cloud infrastructure just for hypothetical readiness.
