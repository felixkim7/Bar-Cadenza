# ai

Background jobs (T004, `jobs.py`) and the dialogue contract (T024): `dialogue.py` (what a provider gets and may return, and the check a reply passes), `context.py` (the visit's bounded snapshot and recipe candidates) and `mock.py` (the deterministic offline guest). A provider is a `jobs.Provider`; the live one comes with T025. No pygame and no network in this package's game code; follow docs/ARCHITECTURE.md and docs/AI_DESIGN.md.
