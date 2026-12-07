"""T017 round 1a (D030): tilting down to the work station and back up, by key or arrow, with
whatever is picked coming along and the counter out of reach meanwhile; not in the middle of
a pour or stir; the ↓/↑ keys stay with the buttons or an IME composition when those have
them. The conversation and recipe card each shrink sideways to a tab at their edge, the typing field
to one line at the bottom, and expand again."""

import pygame
import pytest
from conftest import glass_on

from bar_cadenza.domain.session import Session
from bar_cadenza.scenes.shell import (
    FIELD_RECT,
    LOOK_DOWN,
    LOOK_UP,
    PANELS,
    RECIPE_RECT,
    SCENE,
    TRANSCRIPT_RECT,
    VIEW_NS,
    WELL,
    Bar,
)

S = 1_000_000_000
E = pygame.event.Event


def open_bar(app, lang="en") -> Bar:
    app.session = Session(language=lang)
    app.go(Bar(app))
    app.frame([], 0)
    glass_on(app.scene.visit)  # a recipe pinned too (D057)
    app.frame([], 0)  # its card rows
    return app.scene


def tap(app, pos):
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=pos, button=1)], 0)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=pos, button=1)], 0)


def key(app, k, dt=0):
    app.frame([E(pygame.KEYDOWN, key=k, mod=0, unicode="", scancode=0)], dt)


def test_down_tilts_to_the_work_station_and_up_comes_back(new_app):
    app = new_app
    bar = open_bar(app)
    start = app.sim.sim_ns
    key(app, pygame.K_DOWN, VIEW_NS // 2)
    assert bar.view == WELL and 0 < bar.down < 1
    assert bar.camera().view.y == pytest.approx(360, abs=1)  # halfway down (eased)
    assert not any(h.startswith(("vessel:", "bottle:", "spoon")) for h in bar.router.holds)
    bar.draw(app.screen)  # the counter going up, the work station coming up from below
    app.frame([], VIEW_NS)
    assert bar.down == 1 and bar.camera().view.y == 720
    assert bar.router.holds["look"] == LOOK_UP
    bar.draw(app.screen)  # its art is the user's: a placeholder until then
    assert app.sim.sim_ns - start == VIEW_NS // 2 + VIEW_NS  # the clock ran all along
    key(app, pygame.K_UP, VIEW_NS)
    assert bar.view == SCENE and bar.down == 0 and bar.camera().view.y == 0
    assert "vessel:glass" in bar.router.holds and bar.router.holds["look"] == LOOK_DOWN


def test_the_arrows_look_down_and_back_up(new_app):
    app = new_app
    bar = open_bar(app)
    tap(app, LOOK_DOWN.center)
    app.frame([], VIEW_NS)
    assert bar.view == WELL and bar.down == 1
    tap(app, LOOK_UP.center)
    app.frame([], VIEW_NS)
    assert bar.view == SCENE and bar.down == 0


def test_what_is_picked_comes_along(new_app):
    app = new_app
    bar = open_bar(app)
    tap(app, bar.router.holds["row:gin"].center)
    key(app, pygame.K_DOWN, VIEW_NS)
    assert bar.visit.bottle == "gin"
    tap(app, bar.router.holds["row:lemon_juice"].center)  # the open card still picks
    assert bar.visit.bottle == "lemon_juice"
    key(app, pygame.K_UP, VIEW_NS)
    tap(app, bar.router.holds["spoon"].center)
    key(app, pygame.K_DOWN, VIEW_NS)
    key(app, pygame.K_UP, VIEW_NS)
    assert bar.visit.spoon


def test_no_tilting_in_the_middle_of_a_pour_or_a_stir(new_app):
    app = new_app
    bar = open_bar(app)
    tap(app, bar.router.holds["row:gin"].center)
    tap(app, bar.router.holds["vessel:glass"].center)  # the pour view
    key(app, pygame.K_DOWN, VIEW_NS)
    assert bar.view == SCENE and bar.notice == "bar.hands_busy"
    pour = bar.router.holds["pour"].center
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=pour, button=1)], 0)
    app.frame([], S)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=pour, button=1)], 0)
    bar.visit.finish_pour(app.sim.sim_ns)
    key(app, pygame.K_DOWN, VIEW_NS)  # still zooming out
    assert bar.view == SCENE
    app.frame([], S)
    tap(app, bar.router.holds["spoon"].center)
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=bar.router.holds["vessel:glass"].center, button=1)], 0)
    assert bar.visit.stir
    key(app, pygame.K_DOWN, VIEW_NS)
    assert bar.view == SCENE and bar.notice == "bar.hands_busy"


def test_the_keys_stay_with_the_buttons_or_a_composition(new_app):
    app = new_app
    bar = open_bar(app)
    key(app, pygame.K_TAB)
    focus = bar.buttons.focus
    key(app, pygame.K_DOWN, VIEW_NS)  # the buttons have the keys: next button
    assert bar.view == SCENE and bar.buttons.focus != focus
    key(app, pygame.K_TAB)
    bar.field.composition = "ㅎ"  # a Korean syllable being composed
    key(app, pygame.K_DOWN, VIEW_NS)
    assert bar.view == SCENE


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_each_panel_shrinks_to_its_edge_and_expands(new_app, lang):
    app = new_app
    bar = open_bar(app, lang)
    full = {"transcript": TRANSCRIPT_RECT, "recipe": RECIPE_RECT, "field": FIELD_RECT}
    rect = {
        "transcript": bar.transcript_rect,
        "recipe": bar.recipe_rect,
        "field": bar.field_rect,
    }
    for panel in PANELS:
        tap(app, bar.arrow_rect(panel).center)
        shrunk, was = rect[panel](), full[panel]
        assert panel in bar.shrunk and shrunk.contains(bar.arrow_rect(panel).inflate(8, 8))
        if panel == "field":  # to the bottom, one line; still the place to type
            assert shrunk.width == was.width and shrunk.height < was.height / 2
            assert shrunk.bottom == was.bottom and bar.router.field_rect == shrunk
        else:  # sideways to a tab at its edge of the screen, full height
            assert shrunk.height == was.height and shrunk.width < was.width / 4
            edge = "left" if panel == "transcript" else "right"
            assert getattr(shrunk, edge) == getattr(was, edge) and shrunk.top == was.top
    assert not any(h.startswith("row:") for h in bar.router.holds)  # the card's rows are hidden
    app.frame([E(pygame.TEXTINPUT, text="hi")], 0)
    assert bar.field.text == "hi"
    bar.draw(app.screen)
    for panel in PANELS:
        tap(app, bar.arrow_rect(panel).center)
        assert rect[panel]() == full[panel]
    assert "row:gin" in bar.router.holds
