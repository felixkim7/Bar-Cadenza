"""Shared fixture: the game App on a headless display (loading art needs a video mode). Plus
the strained pour (D031), which every served shaken or stirred drink now goes through."""

import dataclasses
import json
import os

import pygame
import pytest

from bar_cadenza.app.assets import load_manifest
from bar_cadenza.app.main import LOGICAL_SIZE, MANIFEST, App, load_catalogue, load_strings
from bar_cadenza.app.paths import resource_root
from bar_cadenza.scenes.shell import VIEW_NS
from bar_cadenza.systems.pouring import STRAIN_RATE_UL_PER_S
from bar_cadenza.systems.shaking import CAP_NS, STRAINER_NS

MS, S = 1_000_000, 1_000_000_000
E = pygame.event.Event


@pytest.fixture(autouse=True)
def saved_codes(monkeypatch):
    """The playtest codes 'saved on this computer': a list, never the real Windows Credential
    Manager (T026)."""
    from bar_cadenza.ai import client
    from bar_cadenza.scenes import shell

    saved: list[str] = []
    monkeypatch.setattr(client, "saved_code", lambda: saved[-1] if saved else None)
    monkeypatch.setattr(client, "save_code", lambda code: saved.append(code) or True)
    monkeypatch.setattr(shell, "save_code", client.save_code)
    return saved


@pytest.fixture(autouse=True)
def last_level(monkeypatch):
    """The game plays at the last level (the level cheat, T032) unless a test sets one, so
    every recipe and bottle is open as before levels; a test of locks sets `cheat_level`
    (None: the level earned) or passes a Progress itself."""
    monkeypatch.setenv("BAR_CADENZA_LEVEL", "20")


def house(catalogue):
    """`catalogue` with the house recipes only, without the user's imported ones (T040)."""
    data = json.loads((resource_root() / "content/catalog/recipes.json").read_bytes())
    ids = [r["recipe_id"] for r in data["recipes"]]
    return dataclasses.replace(catalogue, recipes={i: catalogue.recipes[i] for i in ids})


@pytest.fixture
def new_app(monkeypatch, tmp_path):
    """Saves go to a temporary folder, never the player's own."""
    monkeypatch.setitem(os.environ, "SDL_VIDEODRIVER", "dummy")
    pygame.display.init()
    pygame.font.init()
    screen = pygame.display.set_mode(LOGICAL_SIZE)
    root = resource_root()
    manifest, catalogue = load_manifest(root / MANIFEST), load_catalogue(root)
    yield App(screen, load_strings(root), root, manifest, catalogue, tmp_path / "saves")
    pygame.display.quit()


def pin(visit):
    """Pin a recipe if none is, as a player would from the book (D057: only the player
    pins): the guest's named one, else the first that can be made, else the first on offer
    (what the card held on its own before T033C)."""
    if visit.recipe_id is None:
        visit.choose_recipe(visit.order.recipe_id or next(iter(visit.makeable), visit.available[0]))
    return visit


def pin_in_game(app) -> None:
    """In the bar: pin a recipe if none is (`pin`); the card's rows come with the next
    frame."""
    if app.scene.visit is not None and app.scene.visit.recipe_id is None:
        pin(app.scene.visit)
        app.frame([], 0)


def glass_on(visit):
    """The pinned recipe's glass on the counter, as if chosen at the work station (D031),
    unless one is there already; a recipe pinned first if none is."""
    if visit.glass_id is None:
        visit.choose_glass(pin(visit).recipe.glass_id)
    return visit


AWAY = (500, 140)  # between the panels, above the counter: nothing there, even zoomed in


def click_away(app) -> None:
    """A click on nothing: ends the pour view (replaced the Finish pour button)."""
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=AWAY, button=1)], 0)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=AWAY, button=1)], 0)


def glass_in_game(app, glass_id=None) -> None:
    """In the bar: down to the work station, click a glass in the rack (the recipe's by
    default), or in the right fridge (a click on its door) if the rack has none; the view
    comes back up."""
    bar = app.scene
    name = f"glass:{glass_id or pin(bar.visit).recipe.glass_id}"
    app.frame([E(pygame.KEYDOWN, key=pygame.K_DOWN, mod=0, unicode="", scancode=0)], VIEW_NS)
    app.frame([], 0)
    if name not in bar.router.holds:
        door = bar.router.holds["fridge:right_fridge"].center
        app.frame([E(pygame.MOUSEBUTTONDOWN, pos=door, button=1)], 0)
        app.frame([E(pygame.MOUSEBUTTONUP, pos=door, button=1)], VIEW_NS)
        app.frame([], 0)
    at = bar.router.holds[name].center
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=at, button=1)], 0)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=at, button=1)], VIEW_NS)
    app.frame([], 0)


def strain(visit, now, vessel="shaker") -> int:
    """Pick `vessel` (the shaker's cap comes off), aim it at the glass (the recipe's, unless
    one is chosen) and hold until it is empty; returns the time after."""
    glass_on(visit)
    visit.pick_source(vessel, now)
    now += max(CAP_NS, STRAINER_NS)
    visit.aim("glass", now)
    assert visit.start_pour(now)
    now += visit.vessels[vessel].total_ul * S // STRAIN_RATE_UL_PER_S + MS
    visit.end_pour(now)
    visit.finish_pour(now)
    return now


def strain_in_game(app, vessel="shaker") -> None:
    """In the bar: click `vessel`, then the glass (the recipe's, unless one is chosen), and
    hold until it is empty."""
    bar = app.scene
    glass_on(bar.visit)
    for name in (f"vessel:{vessel}", "vessel:glass"):
        at = bar.router.holds[name].center
        app.frame([E(pygame.MOUSEBUTTONDOWN, pos=at, button=1)], 0)
        app.frame([E(pygame.MOUSEBUTTONUP, pos=at, button=1)], max(CAP_NS, STRAINER_NS))
    at = bar.router.holds["pour"].center
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=at, button=1)], 0)
    for _ in range(bar.visit.vessels[vessel].total_ul * 10 // STRAIN_RATE_UL_PER_S + 1):
        app.frame([], S // 10)  # a frame advances the game at most 1 s
    app.frame([E(pygame.MOUSEBUTTONUP, pos=at, button=1)], 0)
    assert not bar.visit.vessels[vessel].total_ul
