"""T014: measured pouring and the pour view. Amounts match across frame rates, releasing stops
the pour, and what was actually poured is recorded, into whatever vessel, whatever the recipe
says."""

import pygame
import pytest
from conftest import click_away, glass_on

from bar_cadenza.app.main import load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.catalogue import Technique
from bar_cadenza.domain.session import Session
from bar_cadenza.scenes.shell import (
    GAUGE,
    POUR_ANCHOR,
    REACH_NS,
    TAPER_NS,
    TILT_NS,
    TIN,
    TIP_HOLD_NS,
    TIP_NS,
    ZOOM_NS,
    Bar,
    recipe_lines,
    tip_motion,
)
from bar_cadenza.systems.pouring import JIGGER_UL, POUR_RATE_UL_PER_S, Pour, Vessel
from bar_cadenza.systems.visit import Visit, script_for_shift
from bar_cadenza.ui.bar_view import (
    ZOOM,
    Camera,
    brim,
    draw_liquid,
    filled_rows,
    liquid_rows,
    mixed_color,
    puddle_width,
    view_rect,
)
from bar_cadenza.ui.palette import HONEY_GARLIC

S = 1_000_000_000
E = pygame.event.Event
FPS = [30, 60, 144, 240]


@pytest.fixture(scope="module")
def catalogue():
    return load_catalogue(resource_root())


def new_visit(catalogue) -> Visit:
    """A visit with the recipe's glass on the counter (D031)."""
    return glass_on(Visit(catalogue, script_for_shift(catalogue, 1), 1, "en"))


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


# --- the pour view's geometry (ui/bar_view.py) ---


def test_the_camera_maps_back_and_forth_and_zooms_onto_its_focus():
    whole = Camera(view_rect((610, 510), 0.0, (640, 330)))
    assert whole.zoom == 1 and whole.rect(pygame.Rect(5, 6, 7, 8)) == pygame.Rect(5, 6, 7, 8)
    cam = Camera(view_rect((610, 510), 1.0, (640, 330)))
    assert cam.zoom == ZOOM and cam.point((610, 510)) == (640, 330)
    assert cam.to_scene(cam.point((123, 456))) == pytest.approx((123, 456))
    edge = Camera(view_rect((5, 5), 1.0, (640, 330)))  # kept inside the scene
    assert edge.view.topleft == (0, 0)


def test_a_glass_fills_by_volume_not_height():
    rocks = liquid_rows(((11, 11), (53, 11), (53, 47), (11, 47)))  # straight sides
    assert len(rocks) == 36 and len(filled_rows(rocks, 0.5)) == 18
    assert filled_rows(rocks, 0) == [] and len(filled_rows(rocks, 1.2)) == 36
    coupe = liquid_rows(((12, 9), (59, 9), (55, 21), (40, 28), (31, 28), (16, 21)))
    assert len(filled_rows(coupe, 0.5)) > len(coupe) / 2  # a bowl is narrow at the bottom
    gin_and_campari = mixed_color({"a": 3, "b": 1}, {"a": (0, 0, 0), "b": (200, 100, 40)})
    assert gin_and_campari == (50, 25, 10)


# --- the visit's pour steps (systems/visit.py) ---


def test_any_vessel_can_be_poured_into_and_the_jigger_tipped_into_any(catalogue):
    v = new_visit(catalogue)
    assert not v.start_pour(0) and not v.pick_jigger()  # nothing picked, nothing to tip
    v.pick_bottle("gin")
    v.pick_bottle("gin")
    assert v.bottle is None  # picking it again puts it down
    v.pick_bottle("lemon_juice")
    v.aim("glass", 0)  # not what Bee's Knees says: allowed, recorded, judged later (D028)
    v.start_pour(0)
    v.end_pour(S)
    v.pick_bottle("gin")  # in the pour view a new bottle comes to the same vessel
    assert v.target == "glass" and v.bottle == "gin"
    v.finish_pour(S)
    assert v.target is None and v.bottle is None
    assert v.vessels["glass"].contents == {"lemon_juice": 20_000}
    v.pick_spoon()  # the drink is in the glass: stir it there (T016)
    assert v.start_stir("glass", S, (0, 0), (90, 0))
    v.end_stir(2 * S)
    v.pick_bottle("gin")
    v.aim("jigger", 0)
    v.start_pour(2 * S)
    v.update(3 * S)
    v.end_pour(3 * S)
    v.finish_pour(3 * S)
    assert v.pick_jigger() and v.tipping
    v.tip("glass", 3 * S)
    assert not v.tipping and v.vessels["jigger"].total_ul == 0
    assert v.target == "glass"  # the view stays on the glass for the next bottle
    v.finish_pour(3 * S)
    assert v.drink.additions == {"lemon_juice": 20_000, "gin": 20_000}
    assert v.serve(4 * S) is not None
    assert v.vessels["glass"].contents == {"lemon_juice": 20_000, "gin": 20_000}


# --- in the game ---


def bar_at(app) -> Bar:
    app.session = Session(language="en")
    app.go(Bar(app))
    glass_on(app.scene.visit)  # a recipe pinned too (D057)
    app.frame([], 0)  # its card rows
    return app.scene


def press(app, name, dt=0):
    pos = app.scene.router.holds[name].center
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=pos, button=1)], dt)


def release(app, pos=(1200, 20), dt=0):
    app.frame([E(pygame.MOUSEBUTTONUP, pos=pos, button=1)], dt)


def click(app, name):
    press(app, name)
    release(app)


def click_button(app, action):
    pos = app.scene.buttons.rects()[[a for a, _ in app.scene.buttons.items].index(action)].center
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=pos, button=1)], 0)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=pos, button=1)], 0)


def test_the_pour_view_zooms_in_brings_the_bottle_and_tilts_it_while_held(new_app):
    app = new_app
    bar = bar_at(app)
    click(app, "row:gin")
    jigger = bar.vessel_rects()["jigger"]
    click(app, "vessel:jigger")  # the view zooms in and the bottle comes over
    assert "vessel:shaker" not in bar.router.holds and "row:gin" in bar.router.holds
    for _ in range(10):
        app.frame([], ZOOM_NS // 10)  # each frame draws the zoom part-way
    cam = bar.camera()
    assert (bar.zoom, bar.reach, cam.zoom) == (1.0, 1.0, ZOOM)
    assert bar.router.holds["pour"] == cam.rect(jigger)  # the jigger, twice the size
    assert cam.point((jigger.centerx, jigger.top)) == POUR_ANCHOR
    bar.draw(app.screen)  # the jigger's gauge beside it, only while pouring into it (T017B)
    assert app.screen.get_at(cam.rect(GAUGE, cam.scale).topleft)[:3] == HONEY_GARLIC
    upright = bar.bottle_pose()
    assert upright[1] == 0 and upright[0][0] < jigger.left  # beside the jigger

    press(app, "pour")
    app.frame([], TILT_NS)
    mouth, angle = bar.bottle_pose()
    assert bar.tilt == 1 and angle == -130 and jigger.left < mouth[0] < jigger.right
    assert mouth[1] < jigger.top  # the mouth is over the rim
    release(app)
    app.frame([], TILT_NS)
    assert bar.tilt == 0 and bar.bottle_pose() == upright  # upright again, still close

    click_away(app)  # zoom out; the bottle goes back to its place
    for _ in range(10):
        app.frame([], ZOOM_NS // 10)
    assert (bar.zoom, bar.reach, bar.shown, bar.camera().zoom) == (0, 0, None, 1)
    assert "vessel:shaker" in bar.router.holds and "pour" not in bar.router.holds
    bar.draw(app.screen)  # the gauge gone with the pour view
    assert app.screen.get_at(GAUGE.topleft)[:3] != HONEY_GARLIC
    assert bar.visit.vessels["jigger"].contents == {"gin": 4_000}  # held for 200 ms


@pytest.mark.parametrize("fps", FPS)
def test_a_held_pour_in_the_game_matches_at_every_frame_rate(new_app, fps):
    """Hold for 1.5 s of frames; the recorded amount is 30 ml at any rate (one frame's
    rounding of ns at most), and nothing more flows after the release."""
    app = new_app
    bar = bar_at(app)
    click(app, "row:gin")
    click(app, "vessel:jigger")
    press(app, "pour")
    for _ in range(fps * 3 // 2):
        app.frame([], S // fps)
    release(app)  # outside the jigger: the pour still stops
    measured = bar.visit.drink.events[-1]
    assert measured.action is Technique.MEASURE and measured.vessel_id == "jigger"
    assert abs(measured.amount_ul - 30_000) <= 1 and measured.spilled_ul == 0
    for _ in range(fps):
        app.frame([], S // fps)  # time goes on; the bottle is upright again
    assert bar.visit.vessels["jigger"].contents == {"gin": measured.amount_ul}
    assert not bar.visit.pouring and bar.router.captured is None


def test_a_tip_comes_over_tilts_empties_and_goes_back_in_that_order():
    tilted = REACH_NS + TILT_NS
    assert tip_motion(0) == (0, 0, 0)
    assert tip_motion(REACH_NS) == (1, 0, 0)  # upright beside the vessel
    assert tip_motion(tilted) == (1, 1, 0)  # over the rim
    assert tip_motion(tilted + TIP_HOLD_NS) == (1, 1, 1)  # empty
    assert tip_motion(tilted + TIP_HOLD_NS + TILT_NS) == (1, 0, 1)  # upright again
    assert tip_motion(TIP_NS) == (0, 0, 1) == tip_motion(10 * TIP_NS)  # back in its place


def test_a_click_tips_the_jigger_over_the_vessel_and_puts_it_back(new_app):
    """Click to tip: the transfer is recorded at the click; on screen the jigger comes over,
    tilts about its rim, empties into the glass and goes back, in game time."""
    app = new_app
    bar = bar_at(app)
    click(app, "row:gin")
    click(app, "vessel:jigger")
    press(app, "pour")
    for _ in range(3):
        app.frame([], S // 2)
    release(app)
    click_away(app)
    app.frame([], S)  # zoomed out, the bottle back in its place
    glass = bar.vessel_rects()["glass"]
    click(app, "vessel:jigger")
    click(app, "vessel:glass")
    start = app.sim.sim_ns
    assert bar.visit.vessels["glass"].total_ul == 30_000  # in the record at once
    assert bar.shown_ul("glass", start) == 0  # on screen it is still in the jigger
    assert bar.pour_label().endswith("Pick the next bottle, or Finish pour")
    emptied = bar.app.t("bar.transferred")
    assert emptied not in bar.status_lines(start)  # the notice waits for the pour...
    app.frame([], REACH_NS + TILT_NS)
    rim, angle = bar.jigger_pose(app.sim.sim_ns)
    assert angle == -130 and glass.left < rim[0] < glass.right and rim[1] < glass.top
    assert emptied not in bar.status_lines(app.sim.sim_ns)
    app.frame([], TIP_HOLD_NS)
    assert bar.shown_ul("glass", app.sim.sim_ns) == 30_000
    assert emptied in bar.status_lines(app.sim.sim_ns)  # ...and shows once it has
    app.frame([], TIP_NS - REACH_NS - TILT_NS - TIP_HOLD_NS)
    assert bar.tip is None and bar.jigger_pose(app.sim.sim_ns) is None  # back in its place
    assert bar.visit.target == "glass" and bar.camera().zoom == ZOOM  # ready for the next bottle


def test_a_nearly_full_jigger_brims_and_a_puddle_grows_with_the_spill():
    assert brim(0.85) == 0 and brim(0.9) == 0.5 and brim(1) == 1 == brim(1.2)
    assert puddle_width(0) == 16 and puddle_width(20_000) == 46 and puddle_width(10**7) == 110


def test_a_full_glass_fills_its_top_oval_too():
    rows = [(10, 2, 18), (11, 3, 17)]
    for oval, filled in ((None, False), ((0, 4, 20, 6), True)):
        dst = pygame.Surface((20, 12))
        draw_liquid(dst, rows, (0, 0), 1, (200, 0, 0), oval)
        assert (dst.get_at((10, 7))[0] > 0) is filled  # above the rows, inside the oval
        assert dst.get_at((10, 11))[0] > 0


def test_overflow_runs_from_the_opening_of_a_glass_or_the_open_shaker_tin(new_app):
    bar = bar_at(new_app)
    left, right, y, _ = bar.rim("shaker")
    home = bar.homes[TIN]
    assert (left - home.x, right - home.x, y - home.y) == pytest.approx((5, 56, 10.5), abs=0.1)
    asset, rect = bar.glass_place()
    x, top, w, h = asset.surface
    assert bar.rim("glass")[:3] == (rect.x + x, rect.x + x + w, rect.y + top + h / 2)


def test_the_visit_knows_what_overflowed_each_vessel(catalogue):
    v = new_visit(catalogue)
    v.pick_bottle("lemon_juice")
    v.aim("jigger", 0)
    v.start_pour(0)
    v.update(4 * S)  # 80 ml into a 60 ml jigger, still pouring
    assert v.spills("jigger") == {"lemon_juice": 20_000} and v.spills("glass") == {}
    v.end_pour(4 * S)
    assert v.spills("jigger") == {"lemon_juice": 20_000}  # now from the record


def test_an_overflow_runs_down_the_vessel_and_leaves_a_puddle_until_serving(new_app):
    app = new_app
    bar = bar_at(app)
    click(app, "row:gin")
    click(app, "vessel:jigger")
    press(app, "pour")
    for _ in range(6):
        app.frame([], S // 2)  # 60 ml: brimming, nothing spilled yet
    jigger = bar.visit.vessels["jigger"]
    assert brim(jigger.total_ul / jigger.capacity_ul) == 1
    assert bar.spilled_shown_ul("jigger", app.sim.sim_ns) == 0
    app.frame([], S // 2)
    now = app.sim.sim_ns
    assert bar.spilled_shown_ul("jigger", now) == 10_000
    assert bar.overflow_running("jigger", now) == 1  # running down while it spills
    release(app)
    app.frame([], TAPER_NS // 2)
    assert bar.overflow_running("jigger", app.sim.sim_ns) == pytest.approx(0.5)  # the last falls
    app.frame([], TAPER_NS)
    now = app.sim.sim_ns
    assert bar.overflow_running("jigger", now) == 0
    assert bar.spilled_shown_ul("jigger", now) == 10_000  # the puddle stays
    click_away(app)
    click(app, "vessel:jigger")
    click(app, "vessel:glass")
    click_away(app)
    click_button(app, "serve")
    assert bar.spilled_shown_ul("jigger", app.sim.sim_ns) == 0  # wiped when served


def test_a_jigger_tipped_into_a_full_glass_overflows_as_it_pours(new_app):
    app = new_app
    bar = bar_at(app)
    click(app, "row:lemon_juice")
    click(app, "vessel:glass")
    press(app, "pour")
    for _ in range(18):
        app.frame([], S // 2)  # 180 ml: the coupe is full
    release(app)
    click_away(app)
    click(app, "row:gin")
    click(app, "vessel:jigger")
    press(app, "pour")
    app.frame([], S // 2)  # 10 ml
    release(app)
    click_away(app)
    click(app, "vessel:jigger")
    click(app, "vessel:glass")  # all of it overflows: recorded at the click...
    start = app.sim.sim_ns
    assert bar.visit.spills("glass") == {"gin": 10_000} and bar.notice == "bar.spilled"
    assert bar.spilled_shown_ul("glass", start) == 0  # ...shown as the jigger pours
    assert "Spilled 10.0 ml." not in bar.status_lines(start)  # its notice too
    app.frame([], REACH_NS + TILT_NS + TIP_HOLD_NS)
    now = app.sim.sim_ns
    assert bar.spilled_shown_ul("glass", now) == 10_000 and bar.overflow_running("glass", now) == 1
    assert "Spilled 10.0 ml." in bar.status_lines(now)


def test_losing_focus_mid_pour_stops_it(new_app):
    app = new_app
    bar = bar_at(app)
    click(app, "row:gin")  # the recipe card row picks the bottle too
    click(app, "vessel:shaker")
    press(app, "pour")
    app.frame([], S // 2)
    app.frame([E(pygame.WINDOWFOCUSLOST)], S)
    app.frame([], S)
    assert not bar.visit.pouring and bar.visit.vessels["shaker"].contents == {"gin": 10_000}


def test_the_recorded_amount_is_what_the_player_poured_not_the_recipe(new_app):
    """A short pour, an overflow and free pours are all kept as they happened, into whatever
    vessel the player chose."""
    app = new_app
    bar = bar_at(app)
    visit = bar.visit
    assert visit.recipe_id == "bees_knees"  # 60 ml gin, 22.5 ml lemon, 22.5 ml honey
    click(app, "vessel:jigger")
    assert bar.notice == "bar.pick_bottle"

    def pour(ingredient_id, vessel, seconds):
        click(app, f"row:{ingredient_id}")
        click(app, f"vessel:{vessel}")
        press(app, "pour")
        for _ in range(round(seconds * 2)):
            app.frame([], S // 2)
        release(app)

    pour("gin", "jigger", 1.5)  # 30 ml of the 60 ml asked for
    assert bar.pour_label().endswith("30.0/60 ml")  # the jigger shows what it holds
    click_away(app)
    click(app, "vessel:jigger")
    assert bar.notice == "bar.jigger_picked"
    click(app, "vessel:shaker")
    assert bar.notice == "bar.transferred"
    click_away(app)  # the view stayed on the shaker for the next bottle

    pour("lemon_juice", "jigger", 4)  # 80 ml into a 60 ml jigger
    assert bar.notice == "bar.spilled"
    click_away(app)
    click(app, "vessel:jigger")
    click(app, "vessel:glass")  # tipped into the glass instead of the shaker
    click_away(app)

    pour("honey_syrup", "shaker", 1)  # free-poured: no amount on screen (D028)
    assert "ml" not in bar.pour_label()
    assert all("/" not in text for *_, text, iid in recipe_lines(app, visit) if iid)
    click_away(app)

    poured = [
        (e.action, e.ingredient_id, e.amount_ul, e.spilled_ul, e.vessel_id)
        for e in visit.drink.events
    ]
    assert poured == [
        (Technique.MEASURE, "gin", 30_000, 0, "jigger"),
        (Technique.TRANSFER, "gin", 30_000, 0, "shaker"),
        (Technique.MEASURE, "lemon_juice", 60_000, 20_000, "jigger"),
        (Technique.TRANSFER, "lemon_juice", 60_000, 0, "coupe"),
        (Technique.MEASURE, "honey_syrup", 20_000, 0, "shaker"),
    ]
    assert visit.drink.additions == {"gin": 30_000, "lemon_juice": 60_000, "honey_syrup": 20_000}
    assert visit.recipe.ingredients[0].volume_ul == 60_000  # the target is untouched
    click(app, "vessel:jigger")
    assert bar.notice == "bar.pick_bottle"  # the jigger is empty
    app.frame([], 0)  # the glass draws its lemon juice

    click_button(app, "serve")  # now the card shows what went in, over (+) or under (-)
    card = [text for *_, text, _ in recipe_lines(app, visit)]
    assert card == [
        "Bee's Knees",
        "What went in\tml (±)",
        "Gin\t30.0 (-30.0)",
        "Fresh lemon juice\t60.0 (+37.5)",
        "Honey syrup\t20.0 (-2.5)",
        "Total\t110.0 (+5.0)",
        "Spilled\t20.0",
        "Glass\tCoupe",  # the one it was served in (T017)
        # the evaluation names the same numbers (T019)
        "Result",
        "Craft\t45/100",
        "Fit\t100/100",
        "Gin: 30 ml under\t-15",
        "Fresh lemon juice: 37.5 ml over\t-15",
        "Honey syrup: 2.5 ml under\t-1",
        "Spilled 20 ml\t-9",
        "50 ml left in the shaker\t-10",
        "Mixed only 0 s (needs 3 s)\t",
        "No Lemon twist\t-5",
    ]


def test_an_overflow_shows_how_much_spilled_as_it_happens(new_app):
    app = new_app
    bar = bar_at(app)
    click(app, "row:gin")
    click(app, "vessel:jigger")
    press(app, "pour")
    for _ in range(6):
        app.frame([], S // 2)  # 60 ml: the jigger is full, nothing spilled yet
    assert not any("Spilled" in line for line in bar.status_lines(0))
    app.frame([], S // 2)
    app.frame([], S // 2)
    assert "Spilled 20.0 ml." in bar.status_lines(0)
    release(app)  # the same line stays as the notice
    assert bar.status_lines(0).count("Spilled 20.0 ml.") == 1


def test_a_click_on_nothing_ends_the_pour_view_but_one_on_a_panel_does_not(new_app):
    app = new_app
    bar = bar_at(app)
    click_away(app)  # no pour view: nothing happens
    assert bar.visit.target is None and bar.notice is None
    click(app, "row:gin")
    click(app, "vessel:shaker")
    assert bar.visit.target == "shaker" and app.t("bar.click_away") in bar.status_lines(0)
    at = bar.transcript_rect().center  # the conversation panel is not nothing
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=at, button=1)], 0)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=at, button=1)], 0)
    assert bar.visit.target == "shaker"
    click_away(app)
    assert bar.visit.target is None and bar.visit.bottle is None  # the bottle goes back
    assert "finish" not in [action for action, _ in bar.buttons.items]  # no button for it
