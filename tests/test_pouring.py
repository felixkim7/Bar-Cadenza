"""T014: measured pouring and transfer. Amounts match across frame rates, releasing stops the
pour, and what was actually poured is recorded whatever the recipe says."""

import pygame
import pytest

from bar_cadenza.domain.catalogue import Technique
from bar_cadenza.domain.session import Session
from bar_cadenza.scenes.shell import Bar
from bar_cadenza.systems.pouring import JIGGER_UL, POUR_RATE_UL_PER_S, Pour, Vessel

S = 1_000_000_000
E = pygame.event.Event
FPS = [30, 60, 144, 240]


def poured(rate, steps_ns) -> Pour:
    pour = Pour("gin", Vessel("jigger", 10**9), 0, rate)
    now = 0
    for step in steps_ns:
        now += step
        pour.update(now)
    return pour


@pytest.mark.parametrize("rate", [POUR_RATE_UL_PER_S, 7, 333_333])
def test_the_amount_depends_only_on_the_time_held_not_the_frame_rate(rate):
    """No fraction is lost between frames: 7 µl/s over 1,000 one-ms frames is 7 µl, not 0."""
    frames = [[2 * S * (i + 1) // n - 2 * S * i // n for i in range(n)] for n in [2000, *FPS]]
    uneven = [S // 3, 7, S // 2, S - 7]
    frames.append([*uneven, 2 * S - sum(uneven)])
    two_seconds = [poured(rate, steps) for steps in frames]  # 2 s in frames of every size
    assert {p.poured_ul for p in two_seconds} == {2 * rate}
    assert poured(7, [S // 1000] * 1000).poured_ul == 7


def test_what_does_not_fit_spills_and_is_counted():
    jigger = Vessel("jigger", JIGGER_UL)
    pour = Pour("gin", jigger, 0)
    pour.update(4 * S)  # 80 ml at 20 ml/s into a 60 ml jigger
    assert (pour.poured_ul, pour.landed_ul, pour.spilled_ul) == (80_000, 60_000, 20_000)
    assert jigger.contents == {"gin": 60_000}
    assert Vessel("tin", 100, {"gin": 90}).fill("lime_juice", 30) == 20


# --- in the game ---


def bar_at(app) -> Bar:
    app.session = Session(language="en")
    app.go(Bar(app))
    return app.scene


def press(app, name, dt=0):
    pos = app.scene.router.holds[name].center
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=pos, button=1)], dt)


def release(app, pos=(1200, 20), dt=0):
    app.frame([E(pygame.MOUSEBUTTONUP, pos=pos, button=1)], dt)


def click(app, action):
    pos = app.scene.buttons.rects()[[a for a, _ in app.scene.buttons.items].index(action)].center
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=pos, button=1)], 0)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=pos, button=1)], 0)


@pytest.mark.parametrize("fps", FPS)
def test_a_held_pour_in_the_game_matches_at_every_frame_rate(new_app, fps):
    """Hold the jigger for 1.5 s of frames; the recorded amount is 30 ml at any rate (one
    frame's rounding of ns at most), and nothing more flows after the release."""
    app = new_app
    bar = bar_at(app)
    press(app, "bottle:gin")
    release(app)
    press(app, "pour")
    for _ in range(fps * 3 // 2):
        app.frame([], S // fps)
    release(app)  # outside the jigger: the pour still stops
    measured = bar.visit.drink.events[-1]
    assert measured.action is Technique.MEASURE and measured.vessel_id == "jigger"
    assert abs(measured.amount_ul - 30_000) <= 1 and measured.spilled_ul == 0
    for _ in range(fps):
        app.frame([], S // fps)  # time goes on; the bottle is upright again
    assert bar.visit.jigger.contents == {"gin": measured.amount_ul}
    assert not bar.visit.pouring and bar.router.captured is None


def test_losing_focus_mid_pour_stops_it(new_app):
    app = new_app
    bar = bar_at(app)
    press(app, "row:gin")  # the recipe card row picks the bottle too
    release(app)
    press(app, "pour")
    app.frame([], S // 2)
    app.frame([E(pygame.WINDOWFOCUSLOST)], S)
    app.frame([], S)
    assert not bar.visit.pouring and bar.visit.jigger.contents == {"gin": 10_000}


def test_the_recorded_amount_is_what_the_player_poured_not_the_recipe(new_app):
    """A short pour and an overflow are both kept as they happened."""
    app = new_app
    bar = bar_at(app)
    visit = bar.visit
    assert visit.recipe_id == "bees_knees"  # 60 ml gin, 22.5 ml lemon, 22.5 ml honey
    press(app, "pour")
    assert bar.notice == "bar.pick_bottle" and not visit.pouring
    release(app)

    press(app, "row:gin")
    release(app)
    press(app, "pour")
    app.frame([], S)
    app.frame([], S // 2)
    release(app)  # 1.5 s: 30 ml of the 60 ml asked for
    click(app, "transfer")
    assert bar.notice == "bar.transferred" and visit.jigger.total_ul == 0

    press(app, "row:lemon_juice")
    release(app)
    press(app, "pour")
    for _ in range(4):
        app.frame([], S)
    release(app)  # 4 s: 80 ml into a 60 ml jigger
    assert bar.notice == "bar.spilled"
    click(app, "transfer")
    click(app, "transfer")
    assert bar.notice == "bar.jigger_empty"

    poured = [
        (e.action, e.ingredient_id, e.amount_ul, e.spilled_ul, e.vessel_id)
        for e in visit.drink.events
    ]
    assert poured == [
        (Technique.MEASURE, "gin", 30_000, 0, "jigger"),
        (Technique.TRANSFER, "gin", 30_000, 0, "shaker"),
        (Technique.MEASURE, "lemon_juice", 60_000, 20_000, "jigger"),
        (Technique.TRANSFER, "lemon_juice", 60_000, 0, "shaker"),
    ]
    assert visit.drink.additions == {"gin": 30_000, "lemon_juice": 60_000}
    assert visit.recipe.ingredients[0].volume_ul == 60_000  # the target is untouched
    app.frame([], 0)  # the card and the gauge draw the actual amounts
