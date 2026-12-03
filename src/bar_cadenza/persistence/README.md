# persistence

SQLite saves and migrations. Follow docs/ARCHITECTURE.md and B013.

`saves.py` (T011):
- one file per game in the per-user saves folder;
- the schema version is held in `PRAGMA user_version`, with append-only migrations;
- each operation is one transaction;
- a save the game cannot use is reported (`SaveError`) and left unchanged;
- since T013, `record_visit` stores a finished visit once, keyed by its encounter (migration 2);
- since T023, with its conversation, the facts and tastes told (migration 3); `load_visits` reads them back for the journal;
- since T027, the guests' memories and the summaries to make (migration 4);
- since T030, each visit's result, written with it (migration 5): `apply_judgement` makes a pending one final once, `settle_results` settles the rest (B031).

Add new tables and columns by appending a migration; never edit a released one.
