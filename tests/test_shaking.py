"""T015: shaking. Slow, fast, short and long shakes record distinct metrics on both axes (up/
down, and front/back = left/right on screen); holding still, jitter or a jump of the pointer
is not shaking; the same shake measures the same at every frame rate; the style (pattern,
levels, strength) is read from what was done; in the game the shaker lifts, a meter shows
how hard, and the clock and conversation keep running. The shaker in hand swings about where
it is held, drawn only."""

import math

import pygame
import pytest

from bar_cadenza.domain.catalogue import Technique
from bar_cadenza.domain.session import Session
from bar_cadenza.scenes.shell import SHAKE_AREA, SHAKE_NS, Bar
from bar_cadenza.systems.shaking import CAP_NS, MAX_STROKE, STRAINER_NS, Shake, ShakerTop, style
from bar_cadenza.ui.shaker_swing import SHAKER_G, Swing

S = 1_000_000_000
MS = 1_000_000
E = pygame.event.Event
AT = (790, 500)
FPS = [30, 60, 144, 240]


def up_down(hz, reach):
    return lambda t: (AT[0], AT[1] + reach * math.sin(2 * math.pi * hz * t))


def front_back(hz, reach):
    return lambda t: (AT[0] + reach * math.sin(2 * math.pi * hz * t), AT[1])


def circle(hz, radius):
    w = 2 * math.pi * hz
    return lambda t: (AT[0] + radius * math.cos(w * t), AT[1] + radius * math.sin(w * t))


def levels(n, hz=3, reach=60):
    """Front/back throws; each throw forward turns at the next of `n` heights, 50 px apart."""

    def at(t):
        phase = t * hz
        height = (int(phase) % n - (n - 1) / 2) * 50
        swing = math.sin(2 * math.pi * phase)
        return (AT[0] + reach * swing, AT[1] + height * max(0.0, swing))

    return at


def shaken(path, seconds, fps=60) -> Shake:
    """`path` (a point at t seconds) sampled once a frame, as the pointer would be."""
    shake = Shake(path(0), 0)
    for k in range(1, round(seconds * fps) + 1):
        shake.move(path(k / fps), k * S // fps)
    return shake


def test_slow_fast_short_and_long_shakes_record_distinct_metrics():
    slow, fast = shaken(up_down(2, 30), 4), shaken(up_down(5, 60), 4)
    short, long = shaken(up_down(3, 50), 1.5), shaken(up_down(3, 50), 6)
    assert slow.intensity < 0.25 < 0.75 < fast.intensity  # how hard
    m = {
        name: s.metrics() for name, s in dict(slow=slow, fast=fast, short=short, long=long).items()
    }
    assert m["slow"].strokes_up_down == 16 and m["fast"].strokes_up_down == 40  # how many
    assert m["slow"].reach_up_down == pytest.approx(60, abs=1)  # how far
    assert m["fast"].reach_up_down == pytest.approx(120, abs=1)
    assert m["short"].active_ms < 1_500 < 5_500 < m["long"].active_ms  # how long
    assert short.intensity == pytest.approx(long.intensity, abs=0.02)  # same pace


@pytest.mark.parametrize(
    "path",
    [
        lambda t: AT,  # held still
        lambda t: (AT[0] + 5 * math.sin(40 * t), AT[1] + 5 * math.cos(33 * t)),  # a shaky hand
        lambda t: (AT[0] + 40 * t, AT[1] - 30 * t),  # drifting one way
    ],
)
def test_no_back_and_forth_is_no_shaking(path):
    shake = shaken(path, 3)
    m = shake.metrics()
    assert (m.active_ms, m.strokes_up_down, m.strokes_front_back, shake.intensity) == (0, 0, 0, 0)


def test_a_jump_of_the_pointer_or_a_wild_flick_does_not_dominate():
    steady = shaken(up_down(3, 50), 3)
    jumped = Shake(AT, 0)
    for k in range(1, 181):  # the same shake, but the pointer jumps 600 px away and back
        x, y = up_down(3, 50)(k / 60)
        jumped.move((x + 600, y) if k in (90, 91) else (x, y), k * S // 60)
    assert jumped.metrics().strokes_front_back == 0  # the jump is no stroke
    assert jumped.intensity == pytest.approx(steady.intensity, abs=0.05)
    flick = Shake(AT, 0)  # one huge throw in the middle of a gentle shake counts as MAX_STROKE
    for k in range(1, 181):
        x, y = up_down(2, 20)(k / 60)
        flick.move((x, y - 230) if k == 90 else (x, y), k * S // 60)
    assert max(flick.up_down.strokes()) == MAX_STROKE
    assert flick.intensity < 0.3


@pytest.mark.parametrize(
    ("path", "seconds"),
    [(up_down(3, 50), 4), (front_back(3, 50), 4), (circle(2, 50), 4), (levels(3), 4)],
)
def test_the_same_shake_measures_the_same_at_every_frame_rate(path, seconds):
    runs = {fps: shaken(path, seconds, fps) for fps in FPS}
    base, base_m = runs[60], runs[60].metrics()
    for fps, shake in runs.items():
        m = shake.metrics()
        assert (m.strokes_up_down, m.strokes_front_back, m.levels) == (
            base_m.strokes_up_down,
            base_m.strokes_front_back,
            base_m.levels,
        ), fps
        # the first and last strokes each fall on a frame: two frames at 30 fps
        assert abs(m.active_ms - base_m.active_ms) <= 2 * 1_000 // 30, fps
        assert shake.intensity == pytest.approx(base.intensity, rel=0.1), fps
        assert style(m, shake.intensity) == style(base_m, base.intensity), fps


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (up_down(3, 50), ("up_down", 0, "standard")),
        (front_back(3, 50), ("front_back", 0, "standard")),
        (up_down(2, 25), ("up_down", 0, "gentle")),
        (front_back(5, 60), ("front_back", 0, "vigorous")),
        (circle(2, 50), ("circular", 0, "standard")),
        (levels(2), ("front_back", 2, "standard")),
        (levels(3), ("front_back", 3, "standard")),
        (
            lambda t: (
                AT[0] + 60 * math.sin(6 * math.pi * t),
                AT[1] + 50 * math.sin(6 * math.pi * t),
            ),
            ("diagonal", 0, "vigorous"),  # both axes add up
        ),
    ],
)
def test_the_style_is_read_from_what_was_done(path, expected):
    shake = shaken(path, 4)
    assert style(shake.metrics(), shake.intensity) == expected


def test_the_live_meter_follows_the_last_second():
    shake = shaken(up_down(3, 50), 2)
    assert shake.intensity_now(2 * S) == pytest.approx(shake.intensity, abs=0.1)
    assert shake.intensity_now(4 * S) == 0  # stopped: the meter falls back
    assert shake.live(4 * S) is None  # and there is no style to show


def switched(first, second, seconds, then):
    """`first` for `seconds`, then `second` for `then` seconds, from where `first` ended."""
    end = first(seconds)

    def at(t):
        if t <= seconds:
            return first(t)
        x, y = second(t - seconds)
        return x - AT[0] + end[0], y - AT[1] + end[1]

    return at


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        (up_down(3, 50), front_back(3, 50), "front_back"),
        (front_back(3, 50), up_down(3, 50), "up_down"),
        (up_down(3, 50), circle(2, 50), "circular"),
        (circle(2, 50), front_back(3, 50), "front_back"),
    ],
)
def test_the_live_style_shows_a_change_within_a_second(first, second, expected):
    shake = shaken(switched(first, second, 4, 1), 5)
    assert shake.live(5 * S).pattern == expected  # one second after the change
    assert shake.metrics().pattern != expected  # the hold was mostly the first


def test_a_hold_is_the_pattern_shaken_longest_not_a_mix():
    mostly_front = shaken(switched(up_down(3, 50), front_back(3, 50), 1.5, 3), 4.5)
    mostly_up = shaken(switched(up_down(3, 50), front_back(3, 50), 3, 1.5), 4.5)
    half = shaken(switched(up_down(3, 50), front_back(3, 50), 2, 2), 4)
    assert mostly_front.metrics().pattern == "front_back"
    assert mostly_up.metrics().pattern == "up_down"
    assert half.metrics().pattern in ("up_down", "front_back")  # never "diagonal"


# --- in the game ---


def bar_with_drink(app, lang="en", closed=True) -> Bar:
    """The bar, with gin poured straight into the shaker for 1 s, then closed."""
    app.session = Session(language=lang)
    app.go(Bar(app))
    bar = app.scene
    for name in ("row:gin", "vessel:shaker"):
        tap(app, app.scene.router.holds[name].center)
    pour = bar.router.holds["pour"].center
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=pour, button=1)], 0)
    app.frame([], S)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=pour, button=1)], 0)
    tap(app, button(bar, "finish"))
    app.frame([], S // 2)  # the view zooms back out
    if closed:  # strainer, then cap (D029)
        tap(app, button(bar, "shaker"))
        app.frame([], STRAINER_NS + CAP_NS)
    return bar


def tap(app, pos):
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=pos, button=1)], 0)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=pos, button=1)], 0)


def button(bar, action):
    return bar.buttons.rects()[[a for a, _ in bar.buttons.items].index(action)].center


def shake_in_game(app, path, seconds, fps=60, release=True):
    """Press the shaker, then move the pointer along `path` (offset from where it was
    pressed) once a frame at `fps`."""
    center = app.scene.mix_rect.center
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=center, button=1)], 0)
    for k in range(1, round(seconds * fps) + 1):
        x, y = path(k / fps)
        at = (round(center[0] + x - AT[0]), round(center[1] + y - AT[1]))
        app.frame([E(pygame.MOUSEMOTION, pos=at)], S // fps)
    if release:
        app.frame([E(pygame.MOUSEBUTTONUP, pos=center, button=1)], 0)


def test_the_shaker_is_held_at_the_pointer_and_set_down_with_how_it_was_shaken(new_app):
    app = new_app
    bar = bar_with_drink(app)
    assert bar.shaker_offset(app.sim.sim_ns) is None  # closed, standing on the counter
    shake_in_game(app, up_down(3, 50), 2, release=False)
    shake, now = bar.visit.shake, app.sim.sim_ns
    assert shake is not None and bar.router.captured == "vessel:shaker"
    assert bar.shaker_pose(now)[0] == bar.pointer  # the point grabbed stays under it
    assert bar.tool_label("shaker", now).startswith("Shaking 1.")
    assert "Up–down" in bar.tool_label("shaker", now)
    assert shake.intensity_now(now) > 0.3  # the meter is up
    app.frame([E(pygame.MOUSEBUTTONUP, pos=(1200, 20), button=1)], 0)
    event = bar.visit.drink.events[-1]
    assert event.action is Technique.SHAKE and event.shake.strokes_up_down >= 10
    assert bar.visit.shake is None and bar.notice == "bar.shaken"
    assert bar.status_lines(app.sim.sim_ns)[-1].startswith("Shaken 1.")
    assert bar.shaker_offset(app.sim.sim_ns) is not None  # going back down
    app.frame([], SHAKE_NS)
    assert bar.shaker_offset(app.sim.sim_ns) is None  # open on the counter again


def test_the_shaker_is_held_anywhere_in_the_shaking_area_and_no_further(new_app):
    app = new_app
    bar = bar_with_drink(app)
    center = bar.mix_rect.center
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=center, button=1)], 0)
    assert bar.shaker_pose(app.sim.sim_ns)[0] == center  # picked up where it was pressed
    area = SHAKE_AREA
    for at, held in (
        ((500, 200), (500, 200)),
        ((880, 575), (880, 575)),  # down to the counter
        ((0, 0), area.topleft),  # the pointer has left the area: the shaker stays at its edge
        ((1280, 720), area.bottomright),
    ):
        app.frame([E(pygame.MOUSEMOTION, pos=at)], 0)
        assert bar.shaker_pose(app.sim.sim_ns)[0] == held


def test_the_time_shown_is_all_the_shaking_so_far(new_app):
    app = new_app
    bar = bar_with_drink(app)
    shake_in_game(app, up_down(3, 50), 2)
    first = bar.visit.mixed_ms(app.sim.sim_ns, Technique.SHAKE)
    shake_in_game(app, up_down(3, 50), 1, release=False)
    seconds = f"{(bar.visit.shake.active_ms + first) / 1000:.1f}"
    assert bar.tool_label("shaker", app.sim.sim_ns).startswith(f"Shaking {seconds} s")
    app.frame([E(pygame.MOUSEBUTTONUP, pos=(1200, 20), button=1)], 0)
    assert bar.status_lines(app.sim.sim_ns)[-1].startswith(f"Shaken {seconds} s")
    assert bar.tool_label("shaker", app.sim.sim_ns).endswith(f"Shaken {seconds} s")


def test_holding_the_shaker_still_records_nothing(new_app):
    app = new_app
    bar = bar_with_drink(app, "ko")
    events = len(bar.visit.drink.events)
    shake_in_game(app, lambda t: AT, 2)
    assert len(bar.visit.drink.events) == events and bar.visit.mixed_ms(app.sim.sim_ns) == 0
    assert bar.notice == "bar.not_shaken"


@pytest.mark.parametrize("fps", FPS)
def test_a_shake_in_the_game_records_the_same_at_every_frame_rate(new_app, fps):
    app = new_app
    bar = bar_with_drink(app)
    shake_in_game(app, levels(2), 3, fps)
    event = bar.visit.drink.events[-1]
    m = event.shake
    assert (m.strokes_front_back, m.levels) == (18, 2)
    assert 2_650 <= m.active_ms <= 2_850 and 0.5 <= event.intensity <= 0.7
    assert style(m, event.intensity) == ("front_back", 2, "standard")


def test_holding_the_glass_stirs_it_until_t016(new_app):
    app = new_app
    app.session = Session(language="en")
    app.go(Bar(app))
    bar = app.scene
    for name in ("row:lemon_juice", "vessel:glass"):
        tap(app, bar.router.holds[name].center)
    pour = bar.router.holds["pour"].center
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=pour, button=1)], 0)
    app.frame([], S)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=pour, button=1)], 0)
    tap(app, button(bar, "finish"))
    app.frame([], S // 2)
    glass = bar.vessel_rects()["glass"].center
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=glass, button=1)], 0)
    app.frame([], S)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=glass, button=1)], 0)
    event = bar.visit.drink.events[-1]
    assert event.action is Technique.STIR and event.end_ms - event.start_ms == 1_000
    assert bar.visit.mixed_ms(app.sim.sim_ns, Technique.STIR) == 1_000
    tap(app, bar.mix_rect.center)  # the shaker is empty: nothing to shake
    assert bar.notice == "bar.shaker_empty"


# --- the shaker's top (D029) ---


def test_the_strainer_goes_on_first_then_the_cap_and_they_come_off_the_other_way():
    top, close = ShakerTop(), STRAINER_NS + CAP_NS
    assert top.is_open(0) and not top.open(0)  # nothing to take off
    assert top.close(0) and not top.close(0)  # once
    assert top.strainer.progress(STRAINER_NS // 2) == 0.5 and top.cap.progress(STRAINER_NS) == 0
    assert top.cap.progress(STRAINER_NS + CAP_NS // 2) == 0.5  # the cap only after it
    assert not top.is_closed(close - 1) and top.is_closed(close)
    assert top.open(close)  # the cap comes off first, then the strainer
    assert top.cap.progress(close + CAP_NS) == 0 and top.strainer.progress(close + CAP_NS) == 1
    assert top.is_open(2 * close)
    top.close(2 * close)
    top.uncap(2 * close + 1)  # served while the cap is still going on: off once it has landed
    assert top.cap.progress(3 * close) == 1 and top.cap.progress(3 * close + CAP_NS) == 0
    assert top.strainer.progress(4 * close) == 1  # the strainer stays to strain through


def test_the_shaker_is_closed_to_shake_and_open_to_pour_and_serving_takes_its_cap_off(new_app):
    app = new_app
    bar = bar_with_drink(app, closed=False)
    visit, top = bar.visit, bar.visit.shaker_top
    tap(app, bar.mix_rect.center)  # open: it cannot be shaken
    assert visit.shake is None and bar.notice == "bar.close_first"
    assert bar.tool_label("shaker", app.sim.sim_ns) == "Shaker · Open · Shaken 0.0 s"
    strainer, cap = (
        bar.homes[part] for part in ("prop_shaker_strainer_idle", "prop_shaker_cap_idle")
    )
    tap(app, button(bar, "shaker"))  # Close shaker
    app.frame([], STRAINER_NS // 2)
    now = app.sim.sim_ns
    assert bar.top_rect("prop_shaker_strainer_idle", now) != strainer  # on its way
    assert bar.top_rect("prop_shaker_cap_idle", now) == cap  # waits for the strainer
    tap(app, bar.mix_rect.center)  # while the parts move, a press does nothing
    assert visit.shake is None and bar.notice is None
    app.frame([], STRAINER_NS // 2 + CAP_NS)
    assert top.is_closed(app.sim.sim_ns)
    assert dict(bar.buttons.items)["shaker"] == "Open shaker"
    assert bar.vessel_rects()["shaker"].contains(bar.mix_rect)  # the whole shaker is pressed
    for name in ("row:gin", "vessel:shaker"):  # closed: nothing is poured in
        tap(app, bar.router.holds[name].center)
    assert visit.target is None and bar.notice == "bar.shaker_closed"
    tap(app, bar.router.holds["row:gin"].center)  # put the bottle back
    shake_in_game(app, up_down(3, 50), 2)
    app.frame([], SHAKE_NS)
    assert bar.notice == "bar.shaken" and top.is_closed(app.sim.sim_ns)  # set down closed
    tap(app, button(bar, "serve"))
    assert not top.cap.on and top.strainer.on  # only the cap comes off
    app.frame([], CAP_NS)
    now = app.sim.sim_ns
    assert bar.top_rect("prop_shaker_cap_idle", now) == cap  # back beside the tin
    assert bar.top_rect("prop_shaker_strainer_idle", now) != strainer  # still on the tin


def test_opening_the_shaker_lets_more_be_poured_in(new_app):
    app = new_app
    bar = bar_with_drink(app)
    tap(app, button(bar, "shaker"))  # Open shaker: the cap, then the strainer
    app.frame([], CAP_NS + STRAINER_NS)
    assert bar.visit.shaker_top.is_open(app.sim.sim_ns)
    assert dict(bar.buttons.items)["shaker"] == "Close shaker"
    for name in ("row:lemon_juice", "vessel:shaker"):
        tap(app, bar.router.holds[name].center)
    assert bar.visit.target == "shaker"  # the pour view, on the open tin


def swing_through(grip, path, seconds, fps=60):
    """The whole shaker (body y 15-150 in its image, 56 wide, 60 ml in it) held at `grip` (x
    from its centre line, y), the grip moved along `path(t)` once a frame at `fps`; returns it
    and its angle each frame (degrees)."""
    swing = Swing(15, 150, 56, grip, 60)
    swing.advance(path(0), 0)
    angles = []
    for k in range(1, round(seconds * fps) + 1):
        swing.advance(path(k / fps), S // fps)
        angles.append(math.degrees(swing.angle))
    return swing, angles


def test_the_shaker_in_hand_hangs_from_where_it_is_held_as_on_a_free_hinge():
    still, right = (lambda t: (0, 0)), (lambda t: (200 * min(t / 0.3, 1), 0))
    _, by_top = swing_through((0, 20), right, 4)  # a pendulum: the bottom lags, swings back
    assert max(by_top) > 20 and min(by_top) < -5 and abs(by_top[-1]) < 1
    swing, by_bottom = swing_through((1, 145), still, 3)  # it falls over and dangles,
    assert abs(by_bottom[-1]) > 170 and swing.slide == swing.travel[0]  # contents at the cap
    swing, off_centre = swing_through((10, 20), still, 3)  # its balance point hangs below
    balance = (SHAKER_G * swing.balance_y + 60 * swing.travel[1]) / (SHAKER_G + 60)
    assert off_centre[-1] == pytest.approx(-math.degrees(math.atan2(10, balance - 20)), abs=0.5)
    swing, untouched = swing_through((0, 20), still, 1)
    assert untouched[-1] == 0  # hanging straight, it stays
    swing.advance((500, 500), 0)  # paused: no game time, no motion felt
    assert swing.angle == 0


def test_a_pointer_that_jumps_within_a_moment_is_felt_as_a_hand_could_move():
    swing, fastest = Swing(15, 150, 56, (0, 145), 60), 0.0
    swing.advance((0, 0), 0)
    for k in range(1, 121):  # a front-back shake, each frame followed by one of 10 µs
        x = 80 * math.sin(6 * math.pi * k / 60)
        swing.advance((x, 0), S // 60)
        swing.advance((x + 15, 0), 10_000)  # the pointer moved on, almost no time passed
        fastest = max(fastest, abs(swing.spin))
    assert fastest < 6 * math.tau  # under 6 turns a second, not a blow


@pytest.mark.parametrize("fps", [30, 144])
def test_the_swing_is_about_the_same_at_any_frame_rate(fps):
    shake = lambda t: (80 * math.sin(6 * math.pi * t), 0)  # noqa: E731
    peak = [max(map(abs, swing_through((0, 20), shake, 2, rate)[1])) for rate in (fps, 60)]
    assert peak[0] == pytest.approx(peak[1], rel=0.1)


def test_the_shaker_hangs_from_where_it_was_grabbed_and_lands_upright(new_app):
    app, hanging, metrics = new_app, {}, {}
    for grip_y in (22, 146):  # by the cap, by the bottom of the tin
        bar = bar_with_drink(app)
        press = (bar.shaker_home.x + 33, bar.shaker_home.y + grip_y)  # just off its centre line
        app.frame([E(pygame.MOUSEBUTTONDOWN, pos=press, button=1)], 0)
        for _ in range(120):  # held still for two seconds
            app.frame([], S // 60)
        hanging[grip_y] = abs(math.degrees(bar.shaker_pose(app.sim.sim_ns)[1]))
        for k in range(1, 61):  # a second of front-back shaking
            at = (press[0] + round(80 * math.sin(6 * math.pi * k / 60)), press[1])
            app.frame([E(pygame.MOUSEMOTION, pos=at)], S // 60)
            grip, _ = bar.shaker_pose(app.sim.sim_ns)
            assert grip == at  # held where it was grabbed, at the pointer
            assert bar.held_shaker_rect(app.sim.sim_ns).collidepoint(grip)  # outlined as tilted
        app.frame([E(pygame.MOUSEBUTTONUP, pos=(1200, 20), button=1)], 0)
        metrics[grip_y] = bar.visit.drink.events[-1].shake
        app.frame([], SHAKE_NS)
        assert bar.shaker_pose(app.sim.sim_ns) is None  # landed upright on the counter
    assert hanging[22] < 2 and hanging[146] > 170  # hangs from the cap; dangles from the bottom
    # Only drawn: the shake measures the same (times are whole ms, from a different start).
    assert abs(metrics[22].active_ms - metrics[146].active_ms) <= 1
    same = {"active_ms": 0}
    assert metrics[22].model_copy(update=same) == metrics[146].model_copy(update=same)
