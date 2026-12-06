"""Game entry: startup checks, window, frame loop and scene routing.

Run: uv run python -m bar_cadenza [--seconds S]
"""

import argparse
import hashlib
import json
import logging
import os
import sys
import time
import uuid
from collections.abc import Collection, Mapping
from dataclasses import replace
from functools import partial
from pathlib import Path

import pygame
from dotenv import load_dotenv

from bar_cadenza.ai.client import (
    FINAL,
    LASTING,
    LIVE_TIMEOUT_S,
    RAPPORT_PATH,
    SUMMARY_PATH,
    accept_rapport,
    accept_summary,
    backend_post,
    build_rapport,
    build_summary,
    live_url,
    provider_for,
    reason,
    summary_items,
    transport,
)
from bar_cadenza.ai.dialogue import AIError
from bar_cadenza.ai.jobs import JobResult, JobRunner
from bar_cadenza.ai.memory import SummaryRequest
from bar_cadenza.ai.rapport import RapportRequest
from bar_cadenza.app.assets import AssetError, AssetStore, Manifest, load_manifest
from bar_cadenza.app.audio import Audio
from bar_cadenza.app.clock import NS_PER_S, SimClock
from bar_cadenza.app.paths import CONTENT_DIRS, content_files, resource_root, user_data_dir
from bar_cadenza.domain.catalogue import Catalogue, ContentError, build_catalogue
from bar_cadenza.domain.encounter import VisitRecord
from bar_cadenza.domain.memory import MemoryItem, remember
from bar_cadenza.domain.session import LANGUAGES, Language, Session
from bar_cadenza.persistence.saves import (
    SaveError,
    apply_judgement,
    apply_summary,
    buy,
    create_save,
    delete_save,
    judgement_failed,
    latest_save,
    load_memory,
    load_results,
    load_save,
    load_visits,
    open_books,
    pending_summaries,
    read_save_id,
    record_visit,
    settle_results,
    summary_failed,
    summary_sent,
    write_save,
)
from bar_cadenza.scenes.shell import MainMenu
from bar_cadenza.systems import economy, progression, requests
from bar_cadenza.systems.evaluation import Evaluation
from bar_cadenza.systems.rapport import Rapport, assess, less_silence, unjudgeable
from bar_cadenza.systems.results import Result, from_row, settled, to_row
from bar_cadenza.systems.visit import encounter_id, guests_for_shift
from bar_cadenza.ui.fonts import KOREAN, load_font
from bar_cadenza.ui.palette import BURNT_COFFEE, CHAMPAGNE

log = logging.getLogger(__name__)

LOGICAL_SIZE = (1280, 720)  # B007: every scene draws in these logical pixels
FONT = KOREAN  # required; ui/fonts.py adds a Latin one
MANIFEST = "assets/manifest.json"
# O007 (T009): SDL settings read at pygame.init()/set_mode(), measured by window capture.
DISPLAY_HINTS = {
    "SDL_IME_SHOW_UI": "1",  # native candidate list (e.g. Hanja)
    "SDL_WINDOWS_DPI_AWARENESS": "permonitorv2",  # SDL scales once; Windows does not stretch again
    # ponytail: pygame-ce reads this literal hint name to scale SCALED windows fractionally
    # (fill the window) instead of in whole steps; re-measure after a pygame-ce upgrade.
    "SDL_HINT_RENDER_SCALE_QUALITY": "1",
    "PYGAME_FORCE_SCALE": "photo",  # smooth filtering for that scale
}
WINDOW_SHARE = 0.8  # opening window: 80% of the desktop, keeping 16:9
# SDL2 on Windows freezes the loop while the window is dragged or resized; these events
# arrive in the first frame after, whose gap is then dropped (D022).
STALL_EVENTS = {pygame.WINDOWMOVED, pygame.WINDOWSIZECHANGED}
# A summary the service refused (the reply or the request): counted toward giving it up
# (saves.MAX_ATTEMPTS). A busy, unreachable or spent service only leaves it for later.
REFUSED = {"INVALID_RESPONSE", "INVALID_CONTEXT"}
# A judgement that failed this way would fail again, or cannot be sent: no Retry (T030).
NO_RETRY = {*LASTING, *FINAL, "offline"}


# The packaged game has no .env: it plays live at this public address once a playtest code is
# pasted, and by the guests' scripts until then (T046). Never a token here.
RELEASE_SETTINGS = {
    "BAR_CADENZA_AI_MODE": "live",
    "BAR_CADENZA_AI_URL": "https://bar-cadenza-ai.onrender.com",
}


class StartupError(Exception):
    """A required resource is missing or unreadable; the message names it."""


def load_strings(root: Path) -> dict[str, dict[str, str]]:
    """Check required resources and return UI strings per language."""
    if not (root / FONT).is_file():
        raise StartupError(f"Missing required font: {root / FONT}")
    strings = {}
    for lang in LANGUAGES:
        path = root / "content/locales" / f"{lang}.json"
        try:
            strings[lang] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise StartupError(f"Cannot read required file {path}: {exc}") from exc
    if mismatch := strings["ko"].keys() ^ strings["en"].keys():
        raise StartupError(f"ko.json and en.json keys differ: {sorted(mismatch)}")
    return strings


def load_catalogue(root: Path) -> Catalogue:
    """Validate all authored content before any shift starts (ARCHITECTURE). A new file is
    picked up without code changes."""
    try:
        catalogue = build_catalogue(content_files(root))
    except OSError as exc:
        raise StartupError(f"Cannot read content: {exc}") from exc
    except ContentError as exc:
        raise StartupError(f"Invalid content:\n{exc}") from exc
    if not (catalogue.recipes and catalogue.visits):
        raise StartupError(f"No recipes or guests (visits) found in {', '.join(CONTENT_DIRS)}")
    if catalogue.balance is None:
        raise StartupError(f"No balance data (T019) found in {', '.join(CONTENT_DIRS)}")
    if found := progression.problems(catalogue):
        raise StartupError("Invalid progression (T032):\n" + "\n".join(found))
    if found := [g for g in catalogue.balance.guest_order if g not in catalogue.characters]:
        raise StartupError(f"Invalid balance (T033): guest_order names unknown guests {found}")
    found = [
        f"visit {vid!r}: {problem}"
        for vid, v in catalogue.visits.items()
        if v.recipe_id
        for problem in requests.problems(catalogue, catalogue.recipes[v.recipe_id], v.asked())
    ]
    if found:
        raise StartupError("Invalid requests in the visit scripts (T033B):\n" + "\n".join(found))
    return catalogue


def check_art(catalogue: Catalogue, manifest: Manifest) -> None:
    """Every asset the content names must be in the manifest. (A listed file that is missing
    still shows a placeholder; an unknown ID would not.)"""
    refs = [(f"ingredient {k}", d.asset_id) for k, d in catalogue.ingredients.items()]
    refs += [(f"glass {k}", d.asset_id) for k, d in catalogue.glasses.items()]
    refs += [(f"bottle {k}", d.asset_id) for k, d in catalogue.bottles.items()]
    for k, c in catalogue.characters.items():
        refs += [(f"character {k}", a) for a in (c.portrait_id, *c.expressions.values())]
    if missing := [f"{where}: {a}" for where, a in refs if a and a not in manifest.by_id]:
        raise StartupError(f"Content names art missing from {MANIFEST}:\n" + "\n".join(missing))


def open_window(title: str) -> pygame.Surface:
    """Logical 1280×720 canvas scaled to fill a resizable window, with bars only on the
    axis whose ratio differs (O007). Call after setting DISPLAY_HINTS and pygame.init()."""
    screen = pygame.display.set_mode(LOGICAL_SIZE, pygame.SCALED | pygame.RESIZABLE)
    pygame.display.set_caption(title)
    (dw, dh), (lw, lh) = pygame.display.get_desktop_sizes()[0], LOGICAL_SIZE
    scale = WINDOW_SHARE * min(dw / lw, dh / lh)
    window = pygame.Window.from_display_module()
    window.size = (round(lw * scale), round(lh * scale))
    window.position = pygame.WINDOWPOS_CENTERED
    return screen


class App:
    """Owns the session and its save file, the simulation clock, the assets and the active
    scene (main thread only). Assets load on first use; run() preloads them so the bar opens
    without a stall."""

    def __init__(
        self,
        screen: pygame.Surface,
        strings: dict,
        root: Path,
        manifest: Manifest,
        catalogue: Catalogue,
        saves: Path,
    ):
        self.screen, self.strings, self.catalogue = screen, strings, catalogue
        self.font = load_font(root, 28)
        self.title_font = load_font(root, 44)
        self.small_font = load_font(root, 22)
        self.assets = AssetStore(root / "assets", manifest, self.small_font)
        self.audio = Audio(root / "assets", manifest.sounds, saves.parent / "settings.json")
        self.sim = SimClock()
        self.session: Session | None = None
        self.visits: list[VisitRecord] = []  # the save's finished visits, for the journal (T023)
        self.saves, self.save_path = saves, None
        self.runner: JobRunner | None = None  # dialogue from the AI service; None: the scripts
        self.ai_notice: str | None = None  # why live dialogue is off although asked for
        self.ai_state: str | None = None  # the AI service: connecting, ready or unreachable
        self.ai_url: str | None = None  # live dialogue asked for: the backend (T026)
        self.code_wanted = False  # live dialogue asked for without the developer's token
        self.memory: JobRunner | None = None  # summaries (T027), beside dialogue
        self.sent: dict[str, SummaryRequest] = {}  # summaries in flight, by encounter
        self.results: dict[str, Result] = {}  # the save's visits' results (T030)
        self.judge: JobRunner | None = None  # judgements of conversations (T030)
        self.judging: dict[str, RapportRequest] = {}  # results being judged, by encounter
        # T032: what each level opens; the XP earned; the level cheat (None: the level earned)
        self.unlocks = progression.Unlocks(catalogue)
        self.xp = 0
        cheat = os.environ.get("BAR_CADENZA_LEVEL")
        self.cheat_level: int | None = int(cheat) if cheat else None
        self.seen_level = 1  # the level last shown before a shift: what is new since (T032)
        self.shift_level = 1  # the level played this shift: XP raises it only between shifts
        self._cheat_until = 0.0  # its notice shows until then (time.monotonic)
        # T031: cents, and µl or garnish pieces per inventory item (D048); a new game's till played
        self.cash, self.stock = self._start()
        self.running = True
        self.scene = MainMenu(self)

    # Saves happen at shift boundaries and safe encounter checkpoints (DATA_MODELS): when a game
    # starts, when a visit ends and when a shift ends. Each returns the notice's locale key.
    def new_game(self, language: Language) -> str:
        self.session, self.save_path, self.visits = Session(language=language), None, []
        self.results, self.xp, self.shift_level = {}, 0, 1
        self._forget()
        self.cash, self.stock = self._start()
        self.seen_level = self.level
        return self.save_game(self.session)

    def _start(self) -> tuple[int, dict[str, int]]:
        """A new game's cash, and a pack of each item its level opens (T031, T032)."""
        return self.catalogue.balance.starting_cash, self._packs()

    def _packs(self) -> dict[str, int]:
        """A pack of each item open at the level (T032)."""
        return economy.packs_of(self.catalogue, self.progress.items_open())

    @property
    def level(self) -> int:
        """The bartender's level (T032): the cheat's while one is set, else the one this shift
        is played at (`rise`)."""
        if self.cheat_level is not None:
            return min(max(self.cheat_level, 1), len(self.catalogue.progression.levels))
        return self.shift_level

    def rise(self) -> None:
        """Between shifts (the user's request 2026-12-06): the level rises to the XP's, and each
        item it opens gets its pack (`_grant`). XP earned during a shift waits for this, so
        nothing new appears at the bar mid-shift."""
        self.shift_level = progression.level_for(self.catalogue.progression, self.xp)
        self._grant()

    @property
    def progress(self) -> progression.Progress:
        return progression.Progress(self.unlocks, self.level)

    def bands(self) -> dict[str, str]:
        """Each finished visit's conversation band, by encounter ID, once its result is final
        (T032: a guest's bond counts one still being judged as neutral)."""
        return {eid: r.rapport.band for eid, r in self.results.items() if not r.pending}

    def stage(self, character_id: str) -> tuple:
        """The player's relationship with a guest (T032): (its stage, the bond points, the
        next stage's points or None at the last)."""
        p = self.catalogue.progression
        points = progression.bond(p, self.visits, self.bands(), character_id)
        later = [s.bond for s in p.stages if s.bond > points]
        return progression.stage(p, points), points, later[0] if later else None

    def cheat(self, step: int) -> None:
        """The level cheat, for testing (Ctrl+Shift+↑/↓; BAR_CADENZA_LEVEL at launch): one
        level up or down at once, the screen and the guest's visit included, with a pack of
        each item it opens as a level-up would. Not saved: a restart plays the level earned."""
        self.cheat_level = self.level + step
        self.cheat_level = self.seen_level = self.level  # within 1 and the last
        self._grant()
        progress = self.progress
        if (view := getattr(self.scene, "book", None)) is not None:
            view.book.progress = progress
            view.refresh()
        if (visit := getattr(self.scene, "visit", None)) is not None:
            visit.set_progress(progress)
        self._cheat_until = time.monotonic() + 2

    def _grant(self) -> None:
        """A pack of each item open at the level that has never had one, once: the stock row an
        item gets when it first opens (saves.open_books)."""
        new = {k: n for k, n in self._packs().items() if k not in self.stock}
        if not new:
            return
        if self.save_path is not None:
            try:
                self.cash, self.stock = open_books(self.save_path, self.cash, new)
                return
            except SaveError as exc:
                log.warning("cannot save the new level's packs: %s", exc)
        self.stock |= new

    def continue_game(self) -> str | None:
        """Load the newest save; None on success."""
        if (path := latest_save(self.saves)) is None:
            return "menu.no_save"
        try:
            session, visits, rows = load_save(path), load_visits(path), load_results(path)
            outcomes = {v.encounter_id: v.outcome for v in visits}
            results = {r.encounter_id: from_row(r, outcomes[r.encounter_id]) for r in rows}
        except SaveError as exc:
            log.warning("cannot load save: %s", exc)
            return f"save.{exc.reason}"
        except (ValueError, TypeError) as exc:  # a result that does not parse
            log.warning("cannot load save: %s: a result (%s)", path, type(exc).__name__)
            return "save.unreadable"
        # quitting before a judgement came: not judged (D044), with its tip (T031) and XP (T032)
        late = {eid: settled(r) for eid, r in results.items() if r.pending}
        xps = {eid: r.xp(self.catalogue.progression) for eid, r in late.items()}
        if late:
            try:
                settle_results(
                    path, {eid: r.tip(self.catalogue.balance) for eid, r in late.items()}, xps
                )
            except SaveError as exc:
                log.warning("cannot settle the results: %s", exc)
        before = self.xp, self.shift_level
        self.xp = sum(r.xp or 0 for r in rows) + sum(xps.values())
        # The level the night is played at: what was earned before it (T033), as `rise` set it.
        tonight = {v.encounter_id for v in visits if v.shift >= session.shift}
        earlier = sum(r.xp or 0 for r in rows if r.encounter_id not in tonight)
        earlier += sum(x for eid, x in xps.items() if eid not in tonight)
        self.shift_level = progression.level_for(self.catalogue.progression, earlier)
        try:  # a save from before T031: a new game's; an item its level opens: a pack (T032)
            books = open_books(path, *self._start())
        except SaveError as exc:
            log.warning("cannot load save: %s", exc)
            self.xp, self.shift_level = before
            return f"save.{exc.reason}"
        self.session, self.visits, self.save_path = session, visits, path
        self.results, (self.cash, self.stock) = results | late, books
        self.seen_level = self.level
        self._forget()
        self.summarize()  # what an earlier session left to make
        return None

    def night_begun(self) -> bool:
        """Whether a guest of tonight's has been seen to (T033): a reload goes back to the
        bar for the next one, not before opening, so nothing is bought and no level rises
        mid-night."""
        s = self.session
        guests = guests_for_shift(self.catalogue, s.shift)
        return any(encounter_id(s.shift, g) in s.visited for g in guests)

    def has_save(self) -> bool:
        return latest_save(self.saves) is not None

    def delete_save(self) -> str:
        """Delete the save Continue would load, its guests' memories with it (T027)."""
        if (path := latest_save(self.saves)) is None:
            return "menu.no_save"
        try:
            delete_save(path)
        except SaveError as exc:
            log.warning("cannot delete save: %s", exc)
            return "menu.delete_failed"
        if path == self.save_path:
            self.session, self.save_path, self.visits, self.results = None, None, [], {}
            self._forget()
        return "menu.deleted"

    def finish_visit(
        self,
        visit: VisitRecord,
        drink: Evaluation | None = None,
        busy_lines: Collection[int] = (),
        used: Mapping[str, int] | None = None,
        wasted: Mapping[str, int] | None = None,
        poured: Mapping[str, int] | None = None,
        silence: int = 0,
    ) -> str:
        """A finished visit is saved once, keyed by its encounter, so a reload never replays
        it, with its result (T030): the drink's evaluation and the conversation's, sent to be
        judged unless it cannot be (`unjudgeable`, or no AI service), and what its long waits
        cost the score once judged (`silence`, T033C). With it, once (T031):
        the sale (priced by the bottles the drink served was `poured` from, D048), the stock
        it `used` (of that `wasted`), and the tip and XP (T032) if it is not judged.
        Leaving mid-visit saves nothing: the visit starts over. Its summary goes after."""
        eid, result, request, tip, xp = visit.encounter_id, None, None, 0, 0
        if eid not in self.session.visited:
            why = unjudgeable(visit) or (None if self.judge else "offline")
            if why is None:
                try:
                    request = self._rapport_request(visit, busy_lines)
                except ValueError as exc:  # a visit the contract cannot carry
                    log.warning("cannot build a judgement (%s)", type(exc).__name__)
                    why = "INVALID_CONTEXT"
            used, worth = used or {}, partial(economy.worth, self.catalogue)
            sale = economy.sale(self.catalogue, visit, poured)
            rapport = Rapport(None, "neutral", why)
            result = Result(
                eid, drink, rapport, request is not None, sale, worth(used), worth(wasted or {}),
                silence,
            )  # fmt: skip
            tip = result.tip(self.catalogue.balance) or 0
            xp = result.xp(self.catalogue.progression) or 0
            self.visits.append(visit)
            self.results[eid] = result
        self.session.visited.add(eid)
        notice = self.save_game(self.session, visit, result, tip, used, xp)
        if result is not None:  # after the save, which opens a new file's books first
            self.cash += result.sale + tip
            for item, units in used.items():
                self.stock[item] = max(self.stock.get(item, 0) - units, 0)
            self.xp += xp
        if request is not None:
            self.judging[eid] = request
            self._judge(eid)
        self.summarize()
        return notice

    def _rapport_request(self, visit: VisitRecord, busy_lines: Collection[int]) -> RapportRequest:
        """The judgement's request, with the guest's memory before this visit."""
        summaries, stored = {}, []
        if self.save_path is not None:
            try:
                summaries, stored = load_memory(self.save_path)
            except SaveError as exc:
                log.warning("cannot read the memory: %s", exc)
        return build_rapport(
            visit, busy_lines, self.visits, summaries, stored, self.catalogue,
            self.session.language, self.save_id(),
        )  # fmt: skip

    def _judge(self, eid: str) -> None:
        if self.judge.submit(eid, 0, "rapport", self.judging[eid]) is None:
            self._note(eid, "busy")

    def can_retry(self, eid: str) -> bool:
        """Whether the results screen offers Retry: a judgement failed in a way another try
        may get past (not NO_RETRY), and none is on its way."""
        result = self.results.get(eid)
        return bool(
            result and result.pending and result.rapport.why not in (None, *NO_RETRY)
            and self.judge and eid in self.judging and not self.judge.in_flight(eid)
        )  # fmt: skip

    def judge_again(self, eid: str) -> None:
        """Retry: the very same request, so a judgement the backend already made comes back
        at no cost (its Ledger)."""
        if self.can_retry(eid):
            self._note(eid, None)
            self._judge(eid)

    def _judged(self, job: JobResult) -> None:
        """Score a judgement once if it checks out and its result is still being judged;
        a failure stays pending with its reason (only the code is logged)."""
        request: RapportRequest = job.request.payload
        eid = request.encounter_id
        if self.judging.get(eid) is not request:
            return  # settled already, or another save's
        why = None if job.ok else reason(job.error)
        if why is None:
            try:
                rapport = assess(accept_rapport(job.value, request), self.catalogue.balance)
                silent = self.results[eid].silence  # the long waits' cost (T033C, D057)
                rapport = less_silence(rapport, silent, self.catalogue.balance)
            except AIError as error:
                why = error.code.name
        if why is not None:
            self._note(eid, why)
            return
        del self.judging[eid]
        self.results[eid] = done = replace(self.results[eid], rapport=rapport, pending=False)
        tip, xp = done.tip(self.catalogue.balance), done.xp(self.catalogue.progression)
        self.cash += tip
        if self.save_path is not None:
            try:
                apply_judgement(self.save_path, to_row(done), tip, xp)
            except SaveError as exc:
                log.warning("cannot save the result: %s", exc)
        self.xp += xp

    def _note(self, eid: str, why: str | None) -> None:
        """Why a result's judgement failed so far (None: being asked again)."""
        if why is not None:
            log.warning("no judgement for a visit (%s)", why)  # SCORING: explicit
        self.results[eid] = replace(self.results[eid], rapport=Rapport(None, "neutral", why))
        if self.save_path is not None:
            try:
                judgement_failed(self.save_path, eid, why)
            except SaveError as exc:
                log.warning("cannot note a judgement: %s", exc)

    def settle(self) -> None:
        """The player leaves the results screen (D044): a conversation still being judged is
        not judged, with its failure or 'late', and an answer after this changes nothing. Its
        tip is paid (T031) and its XP earned (T032)."""
        tips, xps = {}, {}
        for eid in self.judging:
            self.results[eid] = done = settled(self.results[eid])
            tips[eid] = done.tip(self.catalogue.balance)
            xps[eid] = done.xp(self.catalogue.progression)
        self.cash += sum(tips.values())
        self._forget()
        if self.save_path is not None:
            try:
                settle_results(self.save_path, tips, xps)
            except SaveError as exc:
                log.warning("cannot settle the results: %s", exc)
        self.xp += sum(xps.values())  # the level rises before the next shift (`rise`)

    def buy(self, packs: Mapping[str, int]) -> str | None:
        """Buy `packs` (per item, D048) between shifts (T031), with the cash: never into debt.
        Returns the notice's locale key; nothing is bought unless it is saved."""
        packs = {k: n for k, n in packs.items() if self.progress.item(k)}  # what is open (T032)
        cents, units = economy.bill(self.catalogue, packs)
        if not units:
            return None
        if cents > self.cash:
            return "stock.short"
        if self.save_path is not None:
            try:
                if not buy(self.save_path, cents, units):
                    return "stock.short"
            except SaveError as exc:
                log.warning("cannot save a purchase: %s", exc)
                return f"save.{exc.reason}"
        self.cash -= cents
        for item, n in units.items():
            self.stock[item] = self.stock.get(item, 0) + n
        return "stock.bought"

    def _forget(self) -> None:
        """Drop the requests of a save no longer played; their answers are ignored."""
        self.sent.clear()
        for eid in self.judging:
            if self.judge is not None:
                self.judge.cancel_encounter(eid)
        self.judging.clear()

    def memory_of(self, character_id: str) -> tuple[str, list[MemoryItem]]:
        """The guest's memory in the save (T027, T028): their summary and their items, the
        game's own included; only the game's own if the save's cannot be read."""
        summaries, stored = {}, []
        if self.save_path is not None:
            try:
                summaries, stored = load_memory(self.save_path)
            except SaveError as exc:
                log.warning("cannot read the memory: %s", exc)
        language = self.session.language
        items = remember(character_id, self.visits, stored, self.catalogue, language)
        return summaries.get(character_id, ""), items

    def summarize(self) -> None:
        """Send the summaries the save has to make (T027), each guest's oldest, in the
        background; nothing without the AI service, or while one is in flight."""
        if self.memory is None or self.save_path is None or self.session is None:
            return
        try:
            todo = [(e, c) for e, c in pending_summaries(self.save_path) if e not in self.sent]
            summaries, items = load_memory(self.save_path) if todo else ({}, [])
        except SaveError as exc:
            log.warning("cannot read the memory: %s", exc)
            return
        for eid, _ in todo:
            if (visit := next((v for v in self.visits if v.encounter_id == eid), None)) is None:
                continue
            try:
                request = build_summary(
                    visit, self.visits, summaries, items, self.catalogue,
                    self.session.language, self.save_id(),
                )  # fmt: skip
                body = request.model_dump_json().encode()
                summary_sent(
                    self.save_path, eid, request.request_id, hashlib.sha256(body).hexdigest()
                )
            except ValueError as exc:  # a visit the contract cannot carry: given up on
                log.warning("cannot build a summary (%s)", type(exc).__name__)
                self._summary_failed(eid, "INVALID_CONTEXT")
                continue
            except SaveError as exc:
                log.warning("cannot note a summary: %s", exc)
                return
            if self.memory.submit(eid, 0, "summary", request):
                self.sent[eid] = request

    def _summarized(self, result: JobResult) -> None:
        """Apply a summary once if it checks out; otherwise it stays to make, until refused
        MAX_ATTEMPTS times. Only the error's code is logged."""
        request: SummaryRequest = result.request.payload
        eid = request.encounter_id
        if self.sent.get(eid) is not request or self.save_path is None:
            return  # from another save, or one deleted
        del self.sent[eid]
        why = None if result.ok else reason(result.error)
        if why is None:
            try:
                reply = accept_summary(result.value, request)
                items = summary_items(reply, request)
                apply_summary(self.save_path, eid, request.request_id, reply.summary, items)
            except AIError as error:
                why = error.code.name
            except SaveError as exc:
                log.warning("cannot save the memory: %s", exc)
                return
            else:
                self.summarize()  # the guest's next one, if any
                return
        self._summary_failed(eid, why)

    def _summary_failed(self, eid: str, why: str) -> None:
        log.info("no summary for a visit (%s)", why)
        try:
            summary_failed(self.save_path, eid, why in REFUSED)
        except SaveError as exc:
            log.warning("cannot note a summary: %s", exc)

    def save_game(
        self,
        snapshot: Session,
        visit: VisitRecord | None = None,
        result: Result | None = None,
        tip: int = 0,
        used: Mapping[str, int] | None = None,
        xp: int = 0,
    ) -> str:
        """On failure the game goes on with its progress in memory; it never claims a save. A
        new file starts with the cash and stock in memory (T031)."""
        try:
            if self.save_path is None:
                self.save_path = create_save(self.saves, snapshot)
                open_books(self.save_path, self.cash, self.stock)
            elif visit is None:
                write_save(self.save_path, snapshot)
            if visit is not None:
                record_visit(self.save_path, visit, result and to_row(result), tip, used, xp)
        except SaveError as exc:
            log.warning("cannot save: %s", exc)
            return f"save.{exc.reason}"
        return "save.done"

    def save_id(self) -> str:
        """The save's ID for AI requests (a correlation field, not authentication; T027 keys
        memories by it); a new one if the game could not be saved."""
        if self.save_path is not None:
            try:
                return read_save_id(self.save_path)
            except SaveError as exc:
                log.warning("cannot read the save's ID: %s", exc)
        return uuid.uuid4().hex

    def t(self, key: str, **values) -> str:
        """String in the session's language."""
        text = self.strings[self.session.language][key]
        return text.format(**values) if values else text

    def bilingual(self, key: str) -> str:
        """Both languages, for screens shown before a language is chosen."""
        ko, en = self.strings["ko"][key], self.strings["en"][key]
        return ko if ko == en else f"{ko} · {en}"

    def connect(self, env: Mapping[str, str] = os.environ) -> None:
        """Start dialogue as the settings ask (again once a playtest code is pasted, T026):
        the runner, and the AI service's state. A runner from before is stopped."""
        self._stop()
        self.ai_url = live_url(env)
        token = env.get("BAR_CADENZA_AI_TOKEN", "").strip()
        self.code_wanted = self.ai_url is not None and not token
        # ponytail: the checking thread sets ai_state; the frame loop only reads it.
        report = partial(setattr, self, "ai_state")
        provider, self.ai_notice = provider_for(env, self.catalogue, report)
        self.runner = JobRunner(provider, timeout_s=LIVE_TIMEOUT_S) if provider else None
        summaries = backend_post(env, self.catalogue, SUMMARY_PATH) if provider else None
        judgements = backend_post(env, self.catalogue, RAPPORT_PATH) if provider else None
        self.memory = (
            JobRunner(transport(summaries), 1, timeout_s=LIVE_TIMEOUT_S) if summaries else None
        )
        self.judge = (
            JobRunner(transport(judgements), 1, timeout_s=LIVE_TIMEOUT_S) if judgements else None
        )
        self.summarize()

    def _stop(self) -> None:
        for runner in (self.runner, self.memory, self.judge):
            if runner is not None:
                runner.shutdown()
        self.runner = self.memory = self.judge = None
        self.sent.clear()

    def go_offline(self, notice: str = "ai.offline") -> None:
        """Live dialogue off for the rest of the session (T026): the guests speak from their
        scripts, the runners' workers stop, summaries wait in the save for a later session and
        a conversation being judged cannot be (T030)."""
        for eid in self.judging:
            self._note(eid, "offline")
        self._stop()
        self.ai_notice, self.ai_state = notice, None

    def go(self, scene) -> None:
        self.scene = scene

    def frame(self, events: list, dt_ns: int) -> None:
        """Events first, so a pause or a drag reported this frame also keeps this frame's
        gap out of game time (D022). Typing and busy actions never stop time."""
        stalled = False
        for event in events:
            if event.type == pygame.QUIT:
                self.running = False
            elif self._cheat_key(event):
                continue
            else:
                stalled |= event.type in STALL_EVENTS
                self.scene.handle(event)
        if not (stalled or getattr(self.scene, "paused", False)):
            self.sim.advance(dt_ns)
        if self.memory is not None:
            for result in self.memory.poll(lambda encounter_id: 0):
                self._summarized(result)
        if self.judge is not None:
            for result in self.judge.poll(lambda encounter_id: 0):
                self._judged(result)
        if update := getattr(self.scene, "update", None):
            update()
        self.audio.loop(getattr(self.scene, "sounding", set()))
        self.scene.draw(self.screen)
        if time.monotonic() < self._cheat_until:  # the cheat's level, over any screen
            text = self.t("cheat.level", level=self.level)
            shown = self.small_font.render(f" {text} ", True, CHAMPAGNE, BURNT_COFFEE)
            self.screen.blit(
                shown, shown.get_rect(midtop=(LOGICAL_SIZE[0] // 2, 48))
            )  # under the clock

    def _cheat_key(self, event) -> bool:
        """Ctrl+Shift+↑/↓ in a game: the level cheat (T032), never passed on."""
        if event.type != pygame.KEYDOWN or self.session is None:
            return False
        if event.key not in (pygame.K_UP, pygame.K_DOWN) or not (
            event.mod & pygame.KMOD_CTRL and event.mod & pygame.KMOD_SHIFT
        ):
            return False
        self.cheat(1 if event.key == pygame.K_UP else -1)
        return True


def _report_startup_error(message: str) -> None:
    if sys.stderr:
        print(message, file=sys.stderr)
    try:  # the windowed build has no console, so also show a native dialog
        pygame.display.message_box(
            "Bar Cadenza",
            f"{message}\n\n필수 파일이 없거나 읽을 수 없습니다.\nA required file is missing or unreadable.",
            message_type="error",
        )
    except pygame.error:
        pass


def load_settings(root: Path) -> None:
    """The developer's .env (never bundled), and in the packaged game RELEASE_SETTINGS; a
    variable already set wins."""
    load_dotenv(root / ".env")
    if getattr(sys, "frozen", False):
        for name, value in RELEASE_SETTINGS.items():
            os.environ.setdefault(name, value)


def run(max_seconds: float | None = None) -> int:
    root = resource_root()
    try:
        strings = load_strings(root)
        manifest = load_manifest(root / MANIFEST)
        catalogue = load_catalogue(root)
        check_art(catalogue, manifest)
    except (StartupError, AssetError) as exc:
        _report_startup_error(str(exc))
        return 1
    for name, value in DISPLAY_HINTS.items():
        os.environ.setdefault(name, value)
    pygame.init()
    app = None
    try:
        screen = open_window(strings["en"]["app.title"])
        pygame.key.set_repeat(500, 33)  # held keys repeat like Windows (D021)
        app = App(screen, strings, root, manifest, catalogue, user_data_dir() / "saves")
        load_settings(root)
        app.connect()
        app.go(MainMenu(app))  # again: whether it offers Paste code is known only now
        for asset in manifest.assets:  # load and scale once, before the clock starts
            app.assets.image(asset.asset_id)
            app.assets.image(asset.asset_id, 2)  # the zoomed pour view (T014)
        limiter = pygame.time.Clock()
        start = last = time.perf_counter_ns()
        while app.running:
            now = time.perf_counter_ns()
            app.frame(pygame.event.get(), now - last)
            last = now
            if max_seconds is not None and now - start >= max_seconds * NS_PER_S:
                break
            pygame.display.flip()
            limiter.tick(60)
    finally:
        if app is not None:
            app._stop()
        pygame.quit()
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Bar Cadenza")
    parser.add_argument("--seconds", type=float, default=None, help="auto-quit after S seconds")
    sys.exit(run(parser.parse_args().seconds))
