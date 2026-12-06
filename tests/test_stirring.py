"""T016: stirring. Turns count across the angle wrap; jitter, strokes across the middle,
part circles and holding still count nothing; turning round is a reversal; the same stir
measures the same at every frame rate. In the game the bar spoon is picked, then a vessel is
held: the view zooms in, the spoon goes round inside with the pointer, and it goes back when
let go; the clock and conversation keep running."""

import math
import random

import pygame
import pytest
from conftest import click_away, glass_on, strain_in_game

from bar_cadenza.domain.catalogue import Technique
from bar_cadenza.domain.encounter import DrinkState, Outcome, Talk
from bar_cadenza.domain.session import Session
from bar_cadenza.scenes.shell import ICE_DRAG, LIFT_NS, SPOON_NS, ZOOM_NS, Bar
from bar_cadenza.systems.stirring import DEAD_ZONE, MAX_GAP_MS, Stir
from bar_cadenza.systems.visit import REPLY_DELAY_NS, Visit, script_for_shift

S = 1_000_000_000
MS = 1_000_000
E = pygame.event.Event
C = (640, 420)  # the middle the pointer circles
FPS = [30, 60, 144, 240]


def circle(hz, radius=90, start=0.0, way=1):
    """Round the middle `hz` times a second, clockwise on screen (way 1) or not (-1)."""
    return lambda t: _at(start + way * math.tau * hz * t, radius)


def _at(angle, radius=90):
    return (C[0] + radius * math.cos(angle), C[1] + radius * math.sin(angle))


def stirred(path, seconds, fps=60) -> Stir:
    """`path` (a point at t seconds) sampled once a frame, as the pointer would be."""
    stir = Stir(C, path(0), 0)
    for k in range(1, round(seconds * fps) + 1):
        stir.move(path(k / fps), k * S // fps)
    return stir


def there_and_back(t):
    """Three turns clockwise in 2 s, then two back in 1.33 s."""
    turns = 1.5 * t if t < 2 else 3 - 1.5 * (t - 2)
    return _at(math.tau * turns)


# --- counting (systems/stirring.py) ---


@pytest.mark.parametrize("start", [math.pi - 0.01, math.pi, -math.pi / 2, 0.3])
@pytest.mark.parametrize("way", [1, -1])
def test_full_turns_count_across_the_angle_wrap(start, way):
    stir = stirred(circle(1.5, start=start, way=way), 2)
    assert stir.rotations == pytest.approx(3, abs=1e-6)
    assert stir.direction == way and stir.metrics().reversals == 0


def test_slow_fast_short_and_long_stirs_record_distinct_metrics():
    slow, fast = stirred(circle(1, 80), 4), stirred(circle(2.5, 80), 4)
    short, long = stirred(circle(2, 80), 1.5), stirred(circle(2, 80), 6)
    assert [round(s.rotations) for s in (slow, fast, short, long)] == [4, 10, 3, 12]
    assert slow.active_ms == pytest.approx(fast.active_ms, abs=100)  # as long, more turns
    assert short.active_ms < 1_500 < 5_800 < long.active_ms
    assert slow.turns_per_s(4 * S) == pytest.approx(1, abs=0.05)
    assert fast.turns_per_s(4 * S) == pytest.approx(2.5, abs=0.05)


def jitter(radius):
    rng = random.Random(radius)
    return lambda t: (C[0] + radius + rng.uniform(-6, 6), C[1] + rng.uniform(-6, 6))


@pytest.mark.parametrize(
    "path",
    [
        lambda t: _at(0.3),  # holding still
        jitter(80),
        jitter(DEAD_ZONE + 8),  # close to the middle, where a small move is a big angle
        lambda t: (C[0] + 100 * math.sin(math.tau * 2 * t), C[1]),  # across the middle
        lambda t: (C[0] + 100 * math.sin(math.tau * 2 * t), C[1] + 25),  # past it
        lambda t: _at(math.radians(150) * math.sin(math.tau * t)),  # 300° arcs, back and forth
        circle(1.5, radius=DEAD_ZONE - 3),  # inside the dead middle
    ],
)
def test_jitter_strokes_across_the_middle_and_part_circles_count_nothing(path):
    stir = stirred(path, 3)
    assert stir.rotations == 0 and stir.metrics().active_ms == 0


def test_turning_round_is_a_reversal_and_both_ways_count():
    stir = stirred(there_and_back, 2 + 2 / 1.5)
    assert stir.rotations == pytest.approx(5, abs=1e-6)
    assert stir.direction == -1 and stir.metrics().reversals == 1

    def wobbly(t):  # going round, but 20° back every half second: not a reversal
        back = math.radians(20) * (t % 0.5 > 0.4)
        return _at(math.tau * 1.5 * t - back)

    stir = stirred(wobbly, 2)
    assert stir.metrics().reversals == 0 and stir.direction == 1
    assert stir.rotations == pytest.approx(3, abs=0.01)


def test_a_jump_of_the_pointer_is_not_counted_and_the_stir_goes_on():
    def jumped(t):  # 2 turns, then the pointer jumps half way round and goes on
        return _at(math.tau * 1.5 * t + (math.pi if t > 4 / 3 else 0))

    stir = stirred(jumped, 8 / 3)
    one_frame = 1.5 / 60  # the frame of the jump is not counted
    assert stir.rotations == pytest.approx(4 - one_frame, abs=1e-6)
    assert stir.metrics().reversals == 0


def test_a_pause_is_not_stirring_time():
    def paused(t):  # 2 turns, 2 s still, 2 turns
        return _at(math.tau * 1.5 * (min(t, 4 / 3) + max(t - 4 / 3 - 2, 0)))

    stir = stirred(paused, 4 / 3 + 2 + 4 / 3)
    once = stirred(circle(1.5), 4 / 3)
    assert stir.rotations == pytest.approx(4, abs=1e-6) and stir.metrics().reversals == 0
    assert 2 * once.active_ms <= stir.active_ms <= 2 * once.active_ms + MAX_GAP_MS // 10
    still = stirred(paused, 4 / 3 + 1.5)  # still for over a second: the meter is down
    assert still.turns_per_s(round((4 / 3 + 1.5) * S)) == 0


@pytest.mark.parametrize("fps", FPS)
def test_the_same_stir_measures_the_same_at_every_frame_rate(fps):
    stir, at_60 = stirred(there_and_back, 10 / 3, fps), stirred(there_and_back, 10 / 3)
    assert stir.rotations == pytest.approx(at_60.rotations, abs=0.01)
    assert stir.metrics().reversals == at_60.metrics().reversals == 1
    assert stir.active_ms == pytest.approx(at_60.active_ms, abs=40)


# --- in the game ---


def bar_with_drink(app, vessel="mixing_glass", lang="en") -> Bar:
    """The bar, with gin poured straight into `vessel` for 1 s, the view zoomed back out."""
    app.session = Session(language=lang)
    app.go(Bar(app))
    bar = app.scene
    glass_on(bar.visit)  # a recipe pinned too (D057)
    app.frame([], 0)  # its card rows
    for name in ("row:gin", f"vessel:{vessel}"):
        tap(app, bar.router.holds[name].center)
    pour = bar.router.holds["pour"].center
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=pour, button=1)], 0)
    app.frame([], S)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=pour, button=1)], 0)
    click_away(app)
    app.frame([], S // 2)
    return bar


def tap(app, pos):
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=pos, button=1)], 0)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=pos, button=1)], 0)


def button(bar, action):
    return bar.buttons.rects()[[a for a, _ in bar.buttons.items].index(action)].center


def press_with_spoon(app, vessel="mixing_glass"):
    """Pick the spoon, then press `vessel`; returns where to circle."""
    bar = app.scene
    tap(app, bar.router.holds["spoon"].center)
    assert bar.visit.spoon
    app.frame(
        [E(pygame.MOUSEBUTTONDOWN, pos=bar.router.holds[f"vessel:{vessel}"].center, button=1)], 0
    )
    return bar.stir_centre(vessel)


def stir_in_game(app, turns_per_s, seconds, fps=60, vessel="mixing_glass", release=True):
    """Pick the spoon, press `vessel` and circle the pointer around it at `fps`. The step from
    the press onto the circle is a jump (over 90°), so the first frame's turn is not counted."""
    centre = press_with_spoon(app, vessel)
    for k in range(1, round(seconds * fps) + 1):
        a = math.tau * turns_per_s * k / fps
        at = (round(centre[0] + 90 * math.cos(a)), round(centre[1] + 90 * math.sin(a)))
        app.frame([E(pygame.MOUSEMOTION, pos=at)], S // fps)
    if release:
        app.frame([E(pygame.MOUSEBUTTONUP, pos=(1200, 20), button=1)], 0)


def test_the_spoon_is_picked_then_stirs_the_mixing_glass_and_goes_back(new_app):
    app = new_app
    bar = bar_with_drink(app)
    tap(app, bar.router.holds["spoon"].center)
    assert bar.visit.spoon and bar.notice == "bar.spoon_picked"
    assert bar.tool_label("spoon", 0) == "Bar spoon · Hold a glass and circle to stir"
    assert bar.tool_label("mixing_glass", 0) == "Mixing glass · Hold and circle to stir"
    app.frame([], LIFT_NS)
    assert bar.spoon_up == 1 and bar.spoon_reach == 0  # risen out of its holder
    tap(app, bar.router.holds["spoon"].center)
    assert not bar.visit.spoon  # picked again: put back

    stir_in_game(app, 1.5, 2, release=False)
    visit, now = bar.visit, app.sim.sim_ns
    assert visit.stir and visit.stirring == "mixing_glass"
    assert bar.router.captured == "vessel:mixing_glass" and visit.drink.state is DrinkState.MIXING
    assert bar.zoom == 1 and bar.spoon_reach == 1 and bar.focus == "mixing_glass"
    assert visit.stir.rotations == pytest.approx(3 - 1.5 / 60, abs=0.01)
    assert bar.status_lines(now)[1] == "Stirring 1.9 s · 2 turns"  # 2.975 turns, ~1.9 s round
    assert bar.stir_amount(now)[1] == "2 turns" and bar.status_lines(now)[0].startswith("Time")
    inside = bar.inside("mixing_glass")
    for angle, side in ((0.0, 1), (math.pi, -1)):  # the bowl goes round inside with the pointer
        bar.spoon_angle = angle
        (x, _), _ = bar.spoon_pose()
        assert (x - inside.centerx) * side > 10 and inside.left < x < inside.right

    app.frame([E(pygame.MOUSEBUTTONUP, pos=(1200, 20), button=1)], 0)
    event = visit.drink.events[-1]
    assert event.action is Technique.STIR and event.vessel_id == "mixing_glass"
    assert event.rotations == pytest.approx(3 - 1.5 / 60, abs=0.01) and event.stir.reversals == 0
    assert visit.stir is None and not visit.spoon and visit.drink.state is DrinkState.READY
    assert bar.notice == "bar.stirred" and bar.status_lines(app.sim.sim_ns)[-1] == (
        f"Stirred {event.stir.active_ms / 1000:.1f} s · 2 turns"
    )
    app.frame([], max(SPOON_NS, ZOOM_NS))
    assert bar.spoon_reach == bar.spoon_up == bar.zoom == 0  # back in its holder, zoomed out


def test_the_spoon_stirs_only_a_glass_with_something_in_it(new_app):
    app = new_app
    bar = bar_with_drink(app)
    press_with_spoon(app, "shaker")
    assert bar.notice == "bar.stir_where" and bar.visit.spoon and bar.visit.stir is None
    app.frame([E(pygame.MOUSEBUTTONUP, pos=(1200, 20), button=1)], 0)
    tap(app, bar.router.holds["vessel:glass"].center)  # still in hand; the glass is empty
    assert bar.notice == "bar.nothing_to_stir" and bar.visit.stir is None
    tap(app, bar.router.holds["spoon"].center)  # put back
    tap(app, bar.router.holds["vessel:mixing_glass"].center)  # nothing picked: to strain
    assert bar.visit.source == "mixing_glass" and not bar.visit.mixing
    tap(app, bar.router.holds["vessel:mixing_glass"].center)  # put down
    tap(app, bar.router.holds["vessel:glass"].center)  # nothing picked, nothing in it
    assert bar.notice == "bar.pick_first" and bar.visit.source is None
    tap(app, bar.mix_rect.center)  # the shaker is empty: nothing to shake
    assert bar.notice == "bar.shaker_empty"


def test_holding_still_stirs_nothing_and_the_spoon_still_goes_back(new_app):
    app = new_app
    bar = bar_with_drink(app, lang="ko")
    stir_in_game(app, 0, 2)
    assert [e.action for e in bar.visit.drink.events].count(Technique.STIR) == 0
    assert bar.notice == "bar.not_stirred" and not bar.visit.spoon
    assert bar.visit.drink.state is DrinkState.ASSEMBLING  # never mixed


@pytest.mark.parametrize("fps", FPS)
def test_a_stir_in_the_game_counts_the_same_at_every_frame_rate(new_app, fps):
    app = new_app
    bar = bar_with_drink(app)
    stir_in_game(app, 1.5, 2, fps)
    event = bar.visit.drink.events[-1]
    assert event.rotations == pytest.approx(3 - 1.5 / fps, abs=0.01)  # all but the first frame
    assert event.stir.active_ms == pytest.approx(1_920, abs=25)  # 1,900-1,937 ms


def test_a_built_drink_is_stirred_in_its_glass(new_app):
    app = new_app
    bar = bar_with_drink(app, "glass")
    stir_in_game(app, 2, 2, vessel="glass", release=False)
    assert bar._spoon_in("glass") and bar.focus == "glass"
    app.frame([E(pygame.MOUSEBUTTONUP, pos=(1200, 20), button=1)], 0)
    event = bar.visit.drink.events[-1]
    assert event.vessel_id == bar.visit.vessels["glass"].vessel_id and event.rotations > 3


def test_the_clock_and_conversation_keep_running_while_stirring(new_app):
    app = new_app
    bar = bar_with_drink(app, lang="ko")
    centre = press_with_spoon(app)
    t0 = app.sim.sim_ns

    def round_(k, *events):
        a = math.tau * 1.5 * k / 10
        at = (round(centre[0] + 90 * math.cos(a)), round(centre[1] + 90 * math.sin(a)))
        app.frame([*events, E(pygame.MOUSEMOTION, pos=at)], 100 * MS)

    round_(1, E(pygame.TEXTINPUT, text="잔"))
    round_(2, E(pygame.KEYDOWN, key=pygame.K_RETURN, mod=0, unicode="\r"))  # sent while stirring
    assert bar.encounter.talk is Talk.REQUEST_PENDING and bar.visit.stir
    for k in range(3, 3 + REPLY_DELAY_NS // (100 * MS)):
        round_(k)  # her reply arrives while still stirring
    assert bar.visit.lines[-1].speaker == "guest" and bar.visit.stir.rotations > 2
    assert app.sim.sim_ns - t0 == (2 + REPLY_DELAY_NS // (100 * MS)) * 100 * MS


def test_straining_pours_the_mixing_glass_into_the_glass_and_the_card_shows_the_stir(new_app):
    app = new_app
    bar = bar_with_drink(app)
    stir_in_game(app, 2, 2.5)
    turns = int(bar.visit.drink.events[-1].rotations)
    strain_in_game(app, "mixing_glass")
    tap(app, button(bar, "serve"))
    visit = bar.visit
    assert visit.vessels["mixing_glass"].total_ul == 0
    assert visit.vessels["glass"].contents == {"gin": 20_000}
    assert any(row[2].endswith(f" · {turns} turns") for row in bar._recipe_layout())


# --- the visit (systems/visit.py) ---


def test_a_stirred_drink_counts_as_mixed_once_it_has_gone_round_long_enough(new_app):
    catalogue = new_app.catalogue
    for seconds, outcome in ((4, Outcome.POOR_FIT), (2, Outcome.UNFINISHED)):
        v = Visit(catalogue, script_for_shift(catalogue, 1), 1, "en")
        v.choose_recipe("old_fashioned")  # built and stirred in its glass
        glass_on(v)
        now = 0
        for item in v.recipe.ingredients:
            v.pick_bottle(item.ingredient_id)
            v.aim("glass", now)
            v.start_pour(now)
            now += item.volume_ul * S // 20_000
            v.end_pour(now)
            v.finish_pour(now)
        v.pick_spoon()
        assert v.start_stir("glass", now, C, _at(0))
        for k in range(1, seconds * 60 + 1):
            v.stir_move(_at(math.tau * 1.5 * k / 60), now + k * S // 60)
        now += seconds * S
        v.end_stir(now)
        assert (v.mixed_ms(now) >= catalogue.balance.min_mix_ms) is (seconds == 4)
        assert v.serve(now) is outcome  # she asked for gin; stirred too briefly is unfinished


def test_stirred_ice_goes_round_with_the_spoon_then_coasts(new_app):
    """Ice in the mixing glass goes round the way the spoon does, slower, and keeps going a
    little once the stir stops, then stops (T017)."""
    app = new_app
    bar = bar_with_drink(app)
    bar.visit.pick_ice("small")
    assert bar.visit.add_ice("mixing_glass", app.sim.sim_ns)
    still = bar.ice_heap("mixing_glass")[0][0][2]
    stir_in_game(app, 1, 1)  # one turn
    turned = bar.ice_turn["mixing_glass"]
    assert 0 < turned < math.tau * ICE_DRAG and bar.ice_spin > 0
    assert bar.ice_heap("mixing_glass")[0][0][2] != still  # its cubes moved round
    app.frame([], S // 5)
    assert bar.ice_turn["mixing_glass"] > turned  # coasting
    for _ in range(10):
        app.frame([], S)
    assert bar.ice_spin < 1e-12  # stopped
