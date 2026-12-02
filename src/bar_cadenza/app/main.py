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
from collections.abc import Mapping
from functools import partial
from pathlib import Path

import pygame
from dotenv import load_dotenv

from bar_cadenza.ai.client import (
    LIVE_TIMEOUT_S,
    accept_summary,
    build_summary,
    live_url,
    provider_for,
    reason,
    summary_items,
    summary_post,
    transport,
)
from bar_cadenza.ai.dialogue import AIError
from bar_cadenza.ai.jobs import JobResult, JobRunner
from bar_cadenza.ai.memory import SummaryRequest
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
    apply_summary,
    create_save,
    delete_save,
    latest_save,
    load_memory,
    load_save,
    load_visits,
    pending_summaries,
    read_save_id,
    record_visit,
    summary_failed,
    summary_sent,
    write_save,
)
from bar_cadenza.scenes.shell import MainMenu
from bar_cadenza.ui.fonts import KOREAN, load_font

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
        self.running = True
        self.scene = MainMenu(self)

    # Saves happen at shift boundaries and safe encounter checkpoints (DATA_MODELS): when a game
    # starts, when a visit ends and when a shift ends. Each returns the notice's locale key.
    def new_game(self, language: Language) -> str:
        self.session, self.save_path, self.visits = Session(language=language), None, []
        self.sent.clear()
        return self.save_game(self.session)

    def continue_game(self) -> str | None:
        """Load the newest save; None on success."""
        if (path := latest_save(self.saves)) is None:
            return "menu.no_save"
        try:
            self.session, self.visits = load_save(path), load_visits(path)
        except SaveError as exc:
            log.warning("cannot load save: %s", exc)
            return f"save.{exc.reason}"
        self.save_path = path
        self.sent.clear()
        self.summarize()  # what an earlier session left to make
        return None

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
            self.session, self.save_path, self.visits = None, None, []
            self.sent.clear()
        return "menu.deleted"

    def finish_visit(self, visit: VisitRecord) -> str:
        """A finished visit is saved once, keyed by its encounter, so a reload never replays
        it. Leaving mid-visit saves nothing: the visit starts over. Its summary goes after."""
        if visit.encounter_id not in self.session.visited:
            self.visits.append(visit)
        self.session.visited.add(visit.encounter_id)
        notice = self.save_game(self.session, visit)
        self.summarize()
        return notice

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

    def save_game(self, snapshot: Session, visit: VisitRecord | None = None) -> str:
        """On failure the game goes on with its progress in memory; it never claims a save."""
        try:
            if self.save_path is None:
                self.save_path = create_save(self.saves, snapshot)
            elif visit is None:
                write_save(self.save_path, snapshot)
            if visit is not None:
                record_visit(self.save_path, visit)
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
        post = summary_post(env, self.catalogue) if provider else None
        self.memory = JobRunner(transport(post), 1, timeout_s=LIVE_TIMEOUT_S) if post else None
        self.summarize()

    def _stop(self) -> None:
        for runner in (self.runner, self.memory):
            if runner is not None:
                runner.shutdown()
        self.runner = self.memory = None
        self.sent.clear()

    def go_offline(self, notice: str = "ai.offline") -> None:
        """Live dialogue off for the rest of the session (T026): the guests speak from their
        scripts, the runners' workers stop and summaries wait in the save for a later session."""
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
            else:
                stalled |= event.type in STALL_EVENTS
                self.scene.handle(event)
        if not (stalled or getattr(self.scene, "paused", False)):
            self.sim.advance(dt_ns)
        if self.memory is not None:
            for result in self.memory.poll(lambda encounter_id: 0):
                self._summarized(result)
        if update := getattr(self.scene, "update", None):
            update()
        self.audio.loop(getattr(self.scene, "sounding", set()))
        self.scene.draw(self.screen)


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
