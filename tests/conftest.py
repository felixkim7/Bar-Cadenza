"""Shared fixture: the game App on a headless display (loading art needs a video mode). Plus
the strained pour (D031), which every served shaken or stirred drink now goes through."""

import os

import pygame
import pytest

from bar_cadenza.app.assets import load_manifest
from bar_cadenza.app.main import LOGICAL_SIZE, MANIFEST, App, load_catalogue, load_strings
from bar_cadenza.app.paths import resource_root
from bar_cadenza.systems.pouring import STRAIN_RATE_UL_PER_S
from bar_cadenza.systems.shaking import CAP_NS, STRAINER_NS

MS, S = 1_000_000, 1_000_000_000
E = pygame.event.Event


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


def strain(visit, now, vessel="shaker") -> int:
    """Pick `vessel` (the shaker's cap comes off), aim it at the glass and hold until it is
    empty; returns the time after."""
    visit.pick_source(vessel, now)
    now += max(CAP_NS, STRAINER_NS)
    visit.aim("glass", now)
    assert visit.start_pour(now)
    now += visit.vessels[vessel].total_ul * S // STRAIN_RATE_UL_PER_S + MS
    visit.end_pour(now)
    visit.finish_pour(now)
    return now


def strain_in_game(app, vessel="shaker") -> None:
    """In the bar: click `vessel`, then the glass, and hold until it is empty."""
    bar = app.scene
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
