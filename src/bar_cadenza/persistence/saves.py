"""Save files (T011): SQLite schema and migrations, metadata/language and a minimal snapshot;
finished visits since T013, with their conversations and what was learned since T023; since
T027 the guests' memory (D036): each guest's summary, the items a summary added, and the
summaries still to make (the local request journal), written with the visit they come from
in one transaction. The save and its memory are one file, so deleting it deletes both. Since
T030 each visit's result is written with it too, and made final once (D044). Since T031 the
bar's money is a ledger of cash in and out (the start, each visit's sale and tip, purchases)
that can never sum below zero, and its stock a row per inventory item (each bottle on its
own since D048; the column keeps its name, ingredient_id): the sale and the stock a visit used
go with the visit, its tip with its result's becoming final, once per visit each.

Each new game is its own file in the per-user saves folder, so a damaged or newer-version
save is never overwritten by another game. Every operation is one transaction: a failure
rolls it back and raises SaveError, so nothing claims a save that did not happen. A save the
game cannot use is reported and left byte-for-byte unchanged. Only the explicit fields below
are stored; no objects, threads, futures or keys.
"""

import json
import sqlite3
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, NamedTuple

from bar_cadenza.domain.catalogue import Preferences
from bar_cadenza.domain.encounter import Line, Outcome, VisitRecord
from bar_cadenza.domain.memory import MemoryItem
from bar_cadenza.domain.session import Session

SUFFIX = ".sqlite3"
CONTENT_VERSION = 1  # bump when authored content changes in a way old saves must know (T012+)
# MIGRATIONS[i] upgrades schema version i to i + 1; PRAGMA user_version holds the version.
# Never edit a released migration: append a new one.
MIGRATIONS: tuple[tuple[str, ...], ...] = (
    (
        """CREATE TABLE saves (
            save_id TEXT PRIMARY KEY,
            language TEXT NOT NULL CHECK (language IN ('ko', 'en')),
            content_version INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        ) STRICT""",
        """CREATE TABLE progress (
            save_id TEXT PRIMARY KEY REFERENCES saves (save_id),
            shift INTEGER NOT NULL CHECK (shift >= 1)
        ) STRICT""",
    ),
    (  # T013: finished visits, one row per encounter
        """CREATE TABLE visits (
            encounter_id TEXT PRIMARY KEY,
            save_id TEXT NOT NULL REFERENCES saves (save_id),
            shift INTEGER NOT NULL CHECK (shift >= 1),
            character_id TEXT NOT NULL,
            recipe_id TEXT,
            outcome TEXT NOT NULL,
            finished_at TEXT NOT NULL
        ) STRICT""",
    ),
    (  # T023: the conversation, both sides, as [[speaker, text], ...]; the fact IDs told; the
        # tastes told (Preferences). A visit saved before has none of them.
        "ALTER TABLE visits ADD COLUMN lines TEXT NOT NULL DEFAULT '[]'",
        "ALTER TABLE visits ADD COLUMN facts TEXT NOT NULL DEFAULT '[]'",
        "ALTER TABLE visits ADD COLUMN told TEXT NOT NULL DEFAULT '{}'",
    ),
    (  # T027: who answered ('offline', 'mock', 'live') and which line told each fact (JSON);
        # each guest's summary and the visits it covers; the items a summary added; the
        # summaries to make. A visit saved before has neither, and no summary to make.
        "ALTER TABLE visits ADD COLUMN mode TEXT NOT NULL DEFAULT 'offline'",
        "ALTER TABLE visits ADD COLUMN fact_lines TEXT NOT NULL DEFAULT '{}'",
        """CREATE TABLE memories (
            character_id TEXT PRIMARY KEY,
            summary TEXT NOT NULL,
            covers TEXT NOT NULL,
            updated_at TEXT NOT NULL
        ) STRICT""",
        """CREATE TABLE memory_items (
            item_id TEXT PRIMARY KEY,
            character_id TEXT NOT NULL,
            encounter_id TEXT NOT NULL REFERENCES visits (encounter_id),
            kind TEXT NOT NULL,
            speaker TEXT NOT NULL,
            text TEXT NOT NULL,
            evidence TEXT NOT NULL,
            confirmed INTEGER NOT NULL CHECK (confirmed IN (0, 1)),
            supersedes TEXT
        ) STRICT""",
        """CREATE TABLE summary_jobs (
            encounter_id TEXT PRIMARY KEY REFERENCES visits (encounter_id),
            character_id TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('pending', 'done', 'failed')),
            request_id TEXT,
            payload_hash TEXT,
            attempts INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        ) STRICT""",
    ),
    (  # T030: each finished visit's result, written with it: the drink's evaluation (craft
        # and fit None when nothing was served; findings JSON) and the conversation's (score
        # None when not judged; the checked judgement JSON and the rubric it was judged by).
        # 'pending' while it is being judged, 'final' once judged or settled (D044). A visit
        # saved before has none.
        """CREATE TABLE results (
            encounter_id TEXT PRIMARY KEY REFERENCES visits (encounter_id),
            craft INTEGER CHECK (craft BETWEEN 0 AND 100),
            fit INTEGER CHECK (fit BETWEEN 0 AND 100),
            findings TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('pending', 'final')),
            score INTEGER CHECK (score BETWEEN 0 AND 100),
            band TEXT NOT NULL CHECK (band IN ('low', 'neutral', 'high')),
            why TEXT,
            judgement TEXT,
            rubric TEXT,
            updated_at TEXT NOT NULL
        ) STRICT""",
    ),
    (  # T031: the visit's bill on its result (cents: paid, the stock it used, of that wasted;
        # None before T031); the ledger, in cents (+ in, - out), one sale and one tip a visit and
        # never below zero; the stock left per ingredient (µl, or garnish pieces). A save from
        # before gets a new game's cash and stock when it is next opened (open_books, D043).
        "ALTER TABLE results ADD COLUMN sale INTEGER CHECK (sale >= 0)",
        "ALTER TABLE results ADD COLUMN used INTEGER CHECK (used >= 0)",
        "ALTER TABLE results ADD COLUMN wasted INTEGER CHECK (wasted >= 0)",
        """CREATE TABLE ledger (
            entry_id INTEGER PRIMARY KEY,
            kind TEXT NOT NULL CHECK (kind IN ('start', 'sale', 'tip', 'purchase')),
            encounter_id TEXT REFERENCES visits (encounter_id),
            cents INTEGER NOT NULL,
            items TEXT,
            at TEXT NOT NULL,
            UNIQUE (encounter_id, kind)
        ) STRICT""",
        """CREATE TRIGGER no_debt BEFORE INSERT ON ledger
            WHEN (SELECT coalesce(sum(cents), 0) FROM ledger) + NEW.cents < 0
            BEGIN SELECT RAISE(ABORT, 'not enough cash'); END""",
        """CREATE TABLE stock (
            ingredient_id TEXT PRIMARY KEY,
            units INTEGER NOT NULL CHECK (units >= 0)
        ) STRICT""",
    ),
    (  # T032: the XP a visit earned, written with its result's becoming final, once. None
        # while being judged, and for a visit from before T032, so an older save starts at
        # level 1 (D043). The stock row an item gets when it opens is its free pack.
        "ALTER TABLE results ADD COLUMN xp INTEGER CHECK (xp >= 0)",
    ),
    (  # T033C: what the guest's long waits cost (D050, D057), taken off the score once the
        # conversation is judged; 0 for a visit from before
        "ALTER TABLE results ADD COLUMN silence INTEGER NOT NULL DEFAULT 0 CHECK (silence >= 0)",
    ),
)
MAX_ATTEMPTS = 3  # a summary refused this often is given up (its visit stays)
SCHEMA_VERSION = len(MIGRATIONS)
Reason = Literal["unreadable", "newer", "failed"]


class ResultRow(NamedTuple):
    """A finished visit's result as stored (T030); systems/results.py makes it a `Result`."""

    encounter_id: str
    craft: int | None
    fit: int | None
    findings: str  # JSON
    pending: bool  # the conversation is still being judged
    score: int | None
    band: str
    why: str | None  # not judged, or a judgement's failure so far
    judgement: str | None  # JSON
    rubric: str | None
    sale: int = 0  # cents (T031)
    used: int = 0
    wasted: int = 0
    xp: int | None = None  # as stored (T032); written apart, with the tip
    silence: int = 0  # points the long waits cost a judged score (T033C)


class Books(NamedTuple):
    """The bar's money and stock as stored (T031)."""

    cash: int  # cents
    stock: dict[str, int]  # µl, or garnish pieces, per inventory item (D048)


class SaveError(Exception):
    """A save could not be read or written, and nothing was changed. `reason` selects the
    player message (locale key save.<reason>); the text names the file for the log."""

    def __init__(self, reason: Reason, path: Path, detail: object) -> None:
        super().__init__(f"{path}: {detail}")
        self.reason, self.path = reason, path


def latest_save(folder: Path) -> Path | None:
    """The most recently written save file, or None."""
    files = [p for p in folder.glob(f"*{SUFFIX}") if p.is_file()]
    return max(files, key=lambda p: p.stat().st_mtime_ns, default=None)


def create_save(folder: Path, session: Session) -> Path:
    """Write a new save file for `session` and return its path."""
    created = datetime.now(UTC)
    save_id = uuid.uuid4().hex
    path = folder / f"save-{created:%Y%m%dT%H%M%S}-{save_id[:8]}{SUFFIX}"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path.touch(exist_ok=False)  # never reuse an existing file
    except OSError as exc:
        raise SaveError("failed", path, exc) from exc
    try:
        with _transaction(path) as db:
            _upgrade(db, path)
            stamp = created.isoformat(timespec="seconds")
            row = (save_id, session.language, CONTENT_VERSION, stamp, stamp)
            db.execute("INSERT INTO saves VALUES (?, ?, ?, ?, ?)", row)
            db.execute("INSERT INTO progress VALUES (?, ?)", (save_id, session.shift))
    except (OSError, sqlite3.Error) as exc:
        with suppress(OSError):
            path.unlink()  # the half-made file is our own new one
        raise SaveError("failed", path, exc) from exc
    return path


def load_save(path: Path) -> Session:
    try:
        with _transaction(path) as db:
            _upgrade(db, path)
            rows = db.execute(
                "SELECT language, shift FROM saves JOIN progress USING (save_id)"
            ).fetchall()
            if len(rows) != 1:
                raise SaveError("unreadable", path, f"expected one save record, found {len(rows)}")
            language, shift = rows[0]
            visited = {eid for (eid,) in db.execute("SELECT encounter_id FROM visits")}
            return Session(language=language, shift=shift, visited=visited)
    except (OSError, sqlite3.Error, ValueError) as exc:  # ValueError: a value Session refuses
        raise SaveError("unreadable", path, exc) from exc


def read_save_id(path: Path) -> str:
    try:
        with _transaction(path) as db:
            return db.execute("SELECT save_id FROM saves").fetchone()[0]
    except (OSError, sqlite3.Error, TypeError) as exc:  # TypeError: no save record
        raise SaveError("unreadable", path, exc) from exc


def record_visit(
    path: Path,
    visit: VisitRecord,
    result: ResultRow | None = None,
    tip: int = 0,
    used: Mapping[str, int] | None = None,
    xp: int = 0,
) -> bool:
    """Store a finished visit once (DATA_MODELS: idempotent, keyed by encounter_id), and, if
    the AI answered in it, its summary to make (T027), its result (T030), and its sale, its
    `tip` and `xp` if the result is final (T031, T032) and the stock it `used`, in the same
    transaction. Returns False if it was already stored, which changes nothing."""
    try:
        with _transaction(path) as db:
            _upgrade(db, path)
            now = datetime.now(UTC).isoformat(timespec="seconds")
            row = (
                visit.encounter_id,
                visit.shift,
                visit.character_id,
                visit.recipe_id,
                visit.outcome.value,
                now,
                json.dumps([[line.speaker, line.text] for line in visit.lines], ensure_ascii=False),
                json.dumps(visit.facts),
                visit.told.model_dump_json(exclude_defaults=True),
                visit.mode,
                json.dumps(dict(visit.fact_lines)),
            )
            added = db.execute(
                "INSERT INTO visits (encounter_id, save_id, shift, character_id, recipe_id,"
                " outcome, finished_at, lines, facts, told, mode, fact_lines)"
                " VALUES (?, (SELECT save_id FROM saves), ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (encounter_id) DO NOTHING",
                row,
            ).rowcount
            if added:
                db.execute("UPDATE saves SET updated_at = ?", (now,))
            if added and visit.mode != "offline":
                db.execute(
                    "INSERT INTO summary_jobs (encounter_id, character_id, status, updated_at)"
                    " VALUES (?, ?, 'pending', ?)",
                    (visit.encounter_id, visit.character_id, now),
                )
            if added and result is not None:
                db.execute(
                    "INSERT INTO results (encounter_id, craft, fit, findings, status, score, band,"
                    " why, judgement, rubric, sale, used, wasted, xp, silence, updated_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        *result[:4],
                        "pending" if result.pending else "final",
                        *result[5:13],
                        None if result.pending else xp,
                        result.silence,
                        now,
                    ),
                )
                _pay(db, "sale", visit.encounter_id, result.sale, now)
                _pay(db, "tip", visit.encounter_id, 0 if result.pending else tip, now)
            for iid, units in (used or {}).items() if added else ():
                db.execute(
                    "UPDATE stock SET units = max(units - ?, 0) WHERE ingredient_id = ?",
                    (units, iid),
                )
            return added == 1
    except (OSError, sqlite3.Error) as exc:
        raise SaveError("failed", path, exc) from exc


def load_results(path: Path) -> list[ResultRow]:
    """The finished visits' results, oldest first (T030)."""
    try:
        with _transaction(path) as db:
            _upgrade(db, path)
            rows = db.execute(
                "SELECT encounter_id, craft, fit, findings, status = 'pending', score, band, why,"
                " judgement, rubric, coalesce(sale, 0), coalesce(used, 0), coalesce(wasted, 0), xp,"
                " silence FROM results ORDER BY rowid"
            ).fetchall()
        return [ResultRow(*row[:4], bool(row[4]), *row[5:]) for row in rows]
    except (OSError, sqlite3.Error) as exc:
        raise SaveError("unreadable", path, exc) from exc


def apply_judgement(path: Path, result: ResultRow, tip: int = 0, xp: int = 0) -> bool:
    """Make a result being judged final with its judgement, and pay its `tip` (T031) and
    `xp` (T032), once; False (nothing changed) if it is not being judged: settled already,
    judged or another save's."""
    try:
        with _transaction(path) as db:
            _upgrade(db, path)
            now = _now()
            done = db.execute(
                "UPDATE results SET status = 'final', score = ?, band = ?, why = ?,"
                " judgement = ?, rubric = ?, xp = ?, updated_at = ?"
                " WHERE encounter_id = ? AND status = 'pending'",
                (*result[5:10], xp, now, result.encounter_id),
            ).rowcount
            if done:
                _pay(db, "tip", result.encounter_id, tip, now)
            return done == 1
    except (OSError, sqlite3.Error) as exc:
        raise SaveError("failed", path, exc) from exc


def judgement_failed(path: Path, encounter_id: str, why: str | None) -> None:
    """Note why a result's judgement failed so far (None: asked again); it stays pending."""
    _job(path, "UPDATE results SET why = ?, updated_at = ? WHERE encounter_id = ?"
         " AND status = 'pending'", (why, _now(), encounter_id))  # fmt: skip


def settle_results(
    path: Path, tips: Mapping[str, int] | None = None, xps: Mapping[str, int] | None = None
) -> None:
    """Every result still being judged becomes final, not judged (D044): its failure, or
    'late'; each pays its tip in `tips` (T031) and earns its XP in `xps` (T032). A
    judgement after this changes nothing."""
    try:
        with _transaction(path) as db:
            _upgrade(db, path)
            now = _now()
            pending = db.execute("SELECT encounter_id FROM results WHERE status = 'pending'")
            for (eid,) in pending.fetchall():
                _pay(db, "tip", eid, (tips or {}).get(eid, 0), now)
                db.execute(
                    "UPDATE results SET xp = ? WHERE encounter_id = ?",
                    ((xps or {}).get(eid, 0), eid),
                )
            db.execute(
                "UPDATE results SET status = 'final', why = coalesce(why, 'late'),"
                " updated_at = ? WHERE status = 'pending'",
                (now,),
            )
    except (OSError, sqlite3.Error) as exc:
        raise SaveError("failed", path, exc) from exc


def open_books(path: Path, cash: int, stock: Mapping[str, int]) -> Books:
    """The bar's money and stock (T031); a save without them (new, or from before T031) gets
    `cash` and `stock` first, as does an item new to the content (each bottle, D048)."""
    try:
        with _transaction(path) as db:
            _upgrade(db, path)
            now = _now()
            if db.execute("SELECT 1 FROM ledger WHERE kind = 'start'").fetchone() is None:
                db.execute(
                    "INSERT INTO ledger (kind, cents, at) VALUES ('start', ?, ?)", (cash, now)
                )
            db.executemany("INSERT INTO stock VALUES (?, ?) ON CONFLICT DO NOTHING", stock.items())
            (cash,) = db.execute("SELECT sum(cents) FROM ledger").fetchone()
            return Books(cash, dict(db.execute("SELECT ingredient_id, units FROM stock")))
    except (OSError, sqlite3.Error) as exc:
        raise SaveError("failed", path, exc) from exc


def buy(path: Path, cents: int, units: Mapping[str, int]) -> bool:
    """A purchase of `units` (per item) for `cents`, in one transaction (T031); False,
    changing nothing, if the cash is short."""
    try:
        with _transaction(path) as db:
            _upgrade(db, path)
            (cash,) = db.execute("SELECT coalesce(sum(cents), 0) FROM ledger").fetchone()
            if cash < cents:
                return False
            db.execute(
                "INSERT INTO ledger (kind, cents, items, at) VALUES ('purchase', ?, ?, ?)",
                (-cents, json.dumps(dict(units)), _now()),
            )
            db.executemany(
                "INSERT INTO stock VALUES (?, ?)"
                " ON CONFLICT DO UPDATE SET units = units + excluded.units",
                units.items(),
            )
            return True
    except (OSError, sqlite3.Error) as exc:
        raise SaveError("failed", path, exc) from exc


def _pay(db: sqlite3.Connection, kind: str, encounter_id: str, cents: int, now: str) -> None:
    """A visit's sale or tip, once (nothing if it is nothing)."""
    if cents:
        db.execute(
            "INSERT INTO ledger (kind, encounter_id, cents, at) VALUES (?, ?, ?, ?)"
            " ON CONFLICT DO NOTHING",
            (kind, encounter_id, cents, now),
        )


def load_visits(path: Path) -> list[VisitRecord]:
    """The finished visits, oldest first, with their conversations (T023)."""
    try:
        with _transaction(path) as db:
            _upgrade(db, path)
            rows = db.execute(
                "SELECT encounter_id, shift, character_id, recipe_id, outcome, lines, facts, told,"
                " mode, fact_lines FROM visits ORDER BY rowid"
            ).fetchall()
        return [
            VisitRecord(
                eid,
                shift,
                cid,
                rid,
                Outcome(outcome),
                tuple(_line(*pair) for pair in json.loads(lines)),
                tuple(str(f) for f in json.loads(facts)),
                Preferences.model_validate_json(told),
                mode,
                tuple((str(f), int(i)) for f, i in json.loads(fact_lines).items()),
            )
            for eid, shift, cid, rid, outcome, lines, facts, told, mode, fact_lines in rows
        ]
    except (OSError, sqlite3.Error, ValueError, TypeError) as exc:  # a value that won't parse
        raise SaveError("unreadable", path, exc) from exc


def load_memory(path: Path) -> tuple[dict[str, str], list[MemoryItem]]:
    """Each guest's summary, and the items summaries added, oldest first (T027)."""
    try:
        with _transaction(path) as db:
            _upgrade(db, path)
            summaries = dict(db.execute("SELECT character_id, summary FROM memories"))
            rows = db.execute(
                "SELECT item_id, character_id, encounter_id, kind, speaker, text, evidence,"
                " confirmed, supersedes FROM memory_items ORDER BY rowid"
            ).fetchall()
        items = [
            MemoryItem(
                iid, cid, eid, kind, speaker, text, tuple(json.loads(evidence)),
                "confirmed" if confirmed else "inference", supersedes,
            )
            for iid, cid, eid, kind, speaker, text, evidence, confirmed, supersedes in rows
        ]  # fmt: skip
        return summaries, items
    except (OSError, sqlite3.Error, ValueError, TypeError) as exc:
        raise SaveError("unreadable", path, exc) from exc


def pending_summaries(path: Path) -> list[tuple[str, str]]:
    """The summaries to make: (encounter ID, guest), the oldest of each guest only, since each
    builds on the one before."""
    try:
        with _transaction(path) as db:
            _upgrade(db, path)
            rows = db.execute(
                "SELECT encounter_id, j.character_id FROM summary_jobs j JOIN visits"
                " USING (encounter_id) WHERE status = 'pending' ORDER BY visits.rowid"
            ).fetchall()
    except (OSError, sqlite3.Error) as exc:
        raise SaveError("unreadable", path, exc) from exc
    first: dict[str, str] = {}
    for eid, cid in rows:
        first.setdefault(cid, eid)
    return [(eid, cid) for cid, eid in first.items()]


def summary_sent(path: Path, encounter_id: str, request_id: str, payload_hash: str) -> None:
    """Note the request a summary went out as; only its answer may be applied."""
    _job(path, "UPDATE summary_jobs SET request_id = ?, payload_hash = ?, updated_at = ?"
         " WHERE encounter_id = ?", (request_id, payload_hash, _now(), encounter_id))  # fmt: skip


def summary_failed(path: Path, encounter_id: str, counted: bool) -> None:
    """A summary came back unusable: it stays to make, until MAX_ATTEMPTS `counted` failures
    (a refused reply or request; not a busy, unreachable or spent service) give it up."""
    _job(
        path,
        "UPDATE summary_jobs SET attempts = attempts + ?, status = CASE WHEN attempts + ? >= ?"
        " THEN 'failed' ELSE status END, updated_at = ? WHERE encounter_id = ?"
        " AND status = 'pending'",
        (int(counted), int(counted), MAX_ATTEMPTS, _now(), encounter_id),
    )


def apply_summary(
    path: Path, encounter_id: str, request_id: str, summary: str, items: list[MemoryItem]
) -> bool:
    """Apply a checked summary once, with its items, if it answers the request this visit's
    summary last went out as; False (nothing changed) for a late, repeated or stale one, or
    one from another save."""
    try:
        with _transaction(path) as db:
            _upgrade(db, path)
            job = db.execute(
                "SELECT character_id FROM summary_jobs WHERE encounter_id = ?"
                " AND status = 'pending' AND request_id = ?",
                (encounter_id, request_id),
            ).fetchone()
            if job is None:
                return False
            (character_id,) = job
            now = _now()
            covers = db.execute(
                "SELECT covers FROM memories WHERE character_id = ?", (character_id,)
            ).fetchone()
            covered = [*json.loads(covers[0]), encounter_id] if covers else [encounter_id]
            db.execute(
                "INSERT INTO memories VALUES (?, ?, ?, ?) ON CONFLICT (character_id) DO UPDATE"
                " SET summary = excluded.summary, covers = excluded.covers,"
                " updated_at = excluded.updated_at",
                (character_id, summary, json.dumps(covered), now),
            )
            db.executemany(
                "INSERT INTO memory_items VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (i.item_id, character_id, encounter_id, i.kind, i.speaker, i.text,
                     json.dumps(i.evidence), int(i.status == "confirmed"), i.supersedes)
                    for i in items
                ],
            )  # fmt: skip
            db.execute(
                "UPDATE summary_jobs SET status = 'done', updated_at = ? WHERE encounter_id = ?",
                (now, encounter_id),
            )
            return True
    except (OSError, sqlite3.Error) as exc:
        raise SaveError("failed", path, exc) from exc


def delete_save(path: Path) -> None:
    """Delete a save file, its guests' memories with it."""
    try:
        path.unlink()
        Path(f"{path}-journal").unlink(missing_ok=True)
    except OSError as exc:
        raise SaveError("failed", path, exc) from exc


def _job(path: Path, sql: str, values: tuple) -> None:
    try:
        with _transaction(path) as db:
            _upgrade(db, path)
            db.execute(sql, values)
    except (OSError, sqlite3.Error) as exc:
        raise SaveError("failed", path, exc) from exc


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _line(speaker: str, text: str) -> Line:
    if speaker not in ("you", "guest") or not isinstance(text, str):
        raise ValueError(f"bad line {speaker!r}: {text!r}")
    return Line(speaker, text)


def write_save(path: Path, session: Session) -> None:
    """Store the snapshot; on any failure the file keeps its previous contents."""
    try:
        with _transaction(path) as db:
            _upgrade(db, path)
            now = datetime.now(UTC).isoformat(timespec="seconds")
            db.execute("UPDATE saves SET updated_at = ?", (now,))
            if db.execute("UPDATE progress SET shift = ?", (session.shift,)).rowcount != 1:
                raise SaveError("failed", path, "no progress record")
    except (OSError, sqlite3.Error) as exc:
        raise SaveError("failed", path, exc) from exc


@contextmanager
def _transaction(path: Path) -> Iterator[sqlite3.Connection]:
    """Open an existing file (never create one) as a single transaction: it commits when the
    block completes and rolls back on any error."""
    db = sqlite3.connect(f"{path.absolute().as_uri()}?mode=rw", uri=True, autocommit=True)
    try:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("BEGIN")
        yield db
        db.execute("COMMIT")
    finally:
        if db.in_transaction:
            db.execute("ROLLBACK")
        db.close()


def _upgrade(db: sqlite3.Connection, path: Path) -> None:
    """Check integrity and version, then apply any missing migrations in this transaction."""
    if (result := db.execute("PRAGMA quick_check").fetchone()[0]) != "ok":
        raise SaveError("unreadable", path, f"integrity check: {result}")
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version > SCHEMA_VERSION:
        raise SaveError("newer", path, f"schema {version} is newer than {SCHEMA_VERSION}")
    for statements in MIGRATIONS[version:]:
        for sql in statements:
            db.execute(sql)
    if version < SCHEMA_VERSION:
        db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
