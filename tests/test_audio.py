"""Sound (T042): the files the manifest lists, loops without retriggering, volumes that
persist, no device, and the bar's sounds following its actions."""

import os
import re

import pygame
import pytest
from conftest import MS, E, S, glass_on
from test_pouring import bar_at, click, press, release

from bar_cadenza.app.assets import load_manifest
from bar_cadenza.app.audio import RETRIGGER_MS, STEPS, Audio
from bar_cadenza.app.main import MANIFEST
from bar_cadenza.app.paths import resource_root
from bar_cadenza.scenes.shell import FRIDGE, SCENE, Settings
from bar_cadenza.systems.shaking import CAP_NS, STRAINER_NS

ROOT = resource_root()
SOUNDS = load_manifest(ROOT / MANIFEST).sounds


def test_every_sound_the_bar_plays_is_listed_once_with_its_file():
    ids = [s.sound_id for s in SOUNDS]
    assert len(ids) == len(set(ids))
    assert all((ROOT / "assets" / s.file).is_file() for s in SOUNDS)
    code = (ROOT / "src/bar_cadenza/scenes/shell.py").read_text(encoding="utf-8")
    lines = [x for x in code.splitlines() if re.search(r"\b(play|on\.add)\(", x)]
    played = {name for x in lines for name in re.findall(r'"([a-z_]+)"', x)}
    played |= {"big_ice", "small_ice", "crushed_ice", "shaker_strainer", "shaker_cap"}
    played -= {"fridge"}  # the state it follows
    assert played | {"pour_to_jigger", "bottle_pour"} == {
        s.sound_id for s in SOUNDS if s.kind == "sfx"
    }


@pytest.fixture
def mixer(monkeypatch, tmp_path):
    monkeypatch.setitem(os.environ, "SDL_AUDIODRIVER", "dummy")
    pygame.mixer.init()
    sounds = [s for s in SOUNDS if s.kind == "music" or s.sound_id in ("small_ice", "overflow")]
    yield Audio(ROOT / "assets", sounds, tmp_path / "settings.json")
    pygame.mixer.quit()


def test_a_loop_starts_once_and_a_one_shot_does_not_retrigger(mixer, monkeypatch):
    assert mixer.on and pygame.mixer.music.get_busy()  # the music is looping
    for _ in range(5):
        mixer.loop({"overflow"})
    assert mixer._sounds["overflow"][1].get_num_channels() == 1
    mixer.loop(set())
    assert not mixer._loops
    ice, now = mixer._sounds["small_ice"][1], [1000]
    monkeypatch.setattr(pygame.time, "get_ticks", lambda: now[0])
    mixer.play("small_ice")
    mixer.play("small_ice")
    assert ice.get_num_channels() == 1
    now[0] += RETRIGGER_MS
    mixer.play("small_ice")
    assert ice.get_num_channels() == 2
    mixer.play("unknown")  # its file was missing: nothing


def test_volumes_are_independent_and_kept(mixer):
    mixer.set_volume("music", 0)
    mixer.set_volume("sfx", STEPS + 5)
    assert pygame.mixer.music.get_volume() == 0
    assert mixer._sounds["overflow"][1].get_volume() == 1
    again = Audio(ROOT / "assets", [], mixer.settings)
    assert again.volumes == mixer.volumes and again.volumes.music == 0
    mixer.settings.write_text('{"music": 99}')  # not a volume: the defaults
    assert Audio(ROOT / "assets", [], mixer.settings).volumes.music < STEPS


def test_the_settings_screen_changes_volumes_without_a_device(new_app):
    app, menu = new_app, new_app.scene
    assert not app.audio.on
    app.go(Settings(app, menu))
    bar = app.scene.bars()["ambience"]
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=bar.midleft, button=1)], 0)
    assert app.audio.volumes.ambience == 0
    app.frame([E(pygame.MOUSEMOTION, pos=bar.midright, rel=(1, 0), buttons=(1, 0, 0))], 0)
    assert app.audio.volumes.ambience == STEPS
    app.frame([E(pygame.MOUSEBUTTONUP, pos=bar.midright, button=1)], 0)
    app.frame([E(pygame.KEYDOWN, key=pygame.K_LEFT, mod=0)], 0)  # the row under the pointer
    assert app.audio.volumes.ambience == STEPS - 1
    app.frame([E(pygame.KEYDOWN, key=pygame.K_ESCAPE, mod=0)], 0)
    assert app.scene is menu


def test_the_pause_menu_opens_settings_and_comes_back_paused(new_app):
    app, bar = new_app, bar_at(new_app)
    app.frame([E(pygame.KEYDOWN, key=pygame.K_ESCAPE, mod=0)], 0)
    at = bar.pause_buttons.rects()[1].center
    for kind in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
        app.frame([E(kind, pos=at, button=1)], 0)
    assert isinstance(app.scene, Settings)
    before = app.sim.sim_ns
    app.frame([], S)
    assert app.sim.sim_ns == before  # still paused
    app.frame([E(pygame.KEYDOWN, key=pygame.K_ESCAPE, mod=0)], 0)
    assert app.scene is bar and bar.paused


@pytest.fixture
def heard(new_app, monkeypatch):
    """The one-shots played, in order."""
    played: list[str] = []
    monkeypatch.setattr(new_app.audio, "play", played.append)
    return played


def test_the_fridge_the_bottles_and_the_jigger_are_heard(new_app, heard):
    app, bar = new_app, bar_at(new_app)
    visit = bar.visit
    app.frame([], 0)  # its glass is set down
    heard.clear()
    bar.view = FRIDGE
    app.frame([], 0)
    bar.view = SCENE
    app.frame([], 2 * S)
    assert heard == ["fridge_open", "fridge_close"]
    app.frame([], S)
    heard.clear()

    bottles = app.catalogue.bottles.items()
    bar._take(next(b for b, d in bottles if d.ingredient_id == "gin"))
    app.frame([], 0)
    assert heard == ["set_down_bottle"]  # fetched to the counter
    visit.aim("jigger", app.sim.sim_ns)
    app.frame([], S)
    assert bar.sounding == set()
    press(app, "pour")
    app.frame([], 300 * MS)
    assert bar.sounding == {"pour_to_jigger"}
    for _ in range(4):  # past the brim
        app.frame([], S)
    assert bar.sounding == {"pour_to_jigger", "overflow"}
    release(app)
    app.frame([], S)
    assert bar.sounding == set()
    visit.finish_pour(app.sim.sim_ns)
    app.frame([], S)
    app.frame([], S)
    assert heard == ["set_down_bottle"] * 2  # back on the counter
    visit.pick_jigger()
    click(app, "vessel:shaker")
    app.frame([], 550 * MS)
    assert "jigger_pour" in bar.sounding
    app.frame([], 2 * S)
    assert bar.sounding == set()


def test_ice_the_shaker_and_shaking_are_heard(new_app, heard):
    app, bar = new_app, bar_at(new_app)
    visit = bar.visit
    visit.vessels["shaker"].fill("gin", 60_000)
    app.frame([], 0)  # its glass is set down
    heard.clear()
    visit.pick_ice("small")
    app.frame([], 0)
    assert heard == ["scooping_ice"]
    click(app, "vessel:shaker")
    app.frame([], 600 * MS)
    assert heard == ["scooping_ice"]  # not in it yet
    app.frame([], 300 * MS)
    assert heard == ["scooping_ice", "small_ice"]
    app.frame([], 2 * S)
    heard.clear()

    visit.close_shaker(app.sim.sim_ns)
    app.frame([], STRAINER_NS)
    app.frame([], CAP_NS)
    assert heard == ["shaker_strainer", "shaker_cap"]
    press(app, "vessel:shaker")
    x, y = bar.pointer
    app.frame([], MS)
    assert bar.sounding == set()  # held still

    def move(dy):
        motion = E(pygame.MOUSEMOTION, pos=(x, y + dy), rel=(0, dy), buttons=(1, 0, 0))
        app.frame([motion], 16 * MS)

    move(-40)
    assert bar.sounding == {"shaker_ice"}
    app.frame([], S)
    assert bar.sounding == set()  # held still again
    move(0)
    assert bar.sounding == {"shaker_ice"}
    app.frame([E(pygame.KEYDOWN, key=pygame.K_ESCAPE, mod=0)], 0)
    assert bar.paused and bar.sounding == set()


def test_a_glass_is_set_down_filled_and_served_aloud(new_app, heard):
    app, bar = new_app, bar_at(new_app)
    visit = bar.visit
    app.frame([], 0)  # its glass is set down
    heard.clear()
    visit.glass_id = None
    app.frame([], 0)
    glass_on(visit)
    app.frame([], 0)
    assert heard == ["set_down_glass"]
    visit.pick_bottle("gin")
    visit.aim("glass", app.sim.sim_ns)
    app.frame([], S)
    press(app, "pour")
    app.frame([], S)
    assert bar.sounding == {"bottle_pour"}
    release(app)
    heard.clear()
    visit.serve(app.sim.sim_ns)
    app.frame([], 0)
    assert heard == ["glass_serve"]
