"""T017 round 1b (D031): ice from the well into a vessel (not the jigger or a closed shaker),
taking room there; dilution while shaking or stirring with ice, as documented in
systems/ice.py; straining as its own step, its ice left behind; Serve hands over the glass."""

import pygame
import pytest
from conftest import E, click_away, glass_in_game, strain
from test_visit import S, new_visit, pour, shake

from bar_cadenza.app.main import load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.catalogue import Technique
from bar_cadenza.domain.encounter import DrinkState, InvalidTransition
from bar_cadenza.domain.session import Session
from bar_cadenza.scenes.shell import (
    ICE_FALL_NS,
    REACH_NS,
    SCENE,
    SCOOP,
    TILT_NS,
    TIP_HOLD_NS,
    TIP_NS,
    TOOL_GRIP,
    TOOL_TIP,
    VIEW_NS,
    Bar,
    _area,
    _below,
    _level,
)
from bar_cadenza.systems.ice import ICE_UL, WATER, add_ice, dilute
from bar_cadenza.systems.pouring import Vessel
from bar_cadenza.systems.shaking import CAP_NS, STRAINER_NS
from bar_cadenza.ui.bar_view import wet_fraction


@pytest.fixture(scope="module")
def catalogue():
    return load_catalogue(resource_root())


def test_ice_takes_room_and_melts_as_documented():
    tin = Vessel("shaker", 750_000, {"gin": 100_000})
    assert add_ice(tin, "small") and add_ice(tin, "small")
    assert tin.ice_ul == 2 * ICE_UL["small"] and tin.room_ul == 750_000 - 100_000 - 120_000
    assert dilute(tin, Technique.SHAKE, 10_000, 0.5) == 25_000  # 25% after 10 s at intensity 0.5
    assert dilute(tin, Technique.SHAKE, 10_000, 1.0) == 0  # no further
    assert tin.room_ul == 750_000 - 100_000 - 120_000  # the water came out of the ice
    stirred = Vessel("mixing_glass", 500_000, {"gin": 100_000})
    add_ice(stirred, "crushed")  # melts twice as fast: 15 s of stirring is 30 s's worth
    assert dilute(stirred, Technique.STIR, 15_000) == 20_000
    assert dilute(Vessel("glass", 300_000, {"gin": 100_000}), Technique.STIR, 30_000) == 0  # no ice
    coupe = Vessel("glass", 180_000)
    assert add_ice(coupe, "small") and add_ice(coupe, "small") and add_ice(coupe, "small")
    assert not add_ice(coupe, "small") and coupe.fill("gin", 10_000) == 10_000  # full


def test_ice_goes_where_it_can(catalogue):
    v = new_visit(catalogue)
    v.pick_ice("small")
    for vessel in ("jigger", "nowhere"):
        with pytest.raises(InvalidTransition):
            v.add_ice(vessel, 0)
    assert v.add_ice("shaker", 0) and v.ice is None  # the scoop goes back once it is in
    v.pick_ice("small")
    assert v.add_ice("shaker", 0)
    event = v.drink.events[-1]
    assert (
        event.action is Technique.ADD_ICE
        and event.ice == "small"
        and event.amount_ul == ICE_UL["small"]
    )
    assert event.vessel_id == "shaker" and v.vessels["shaker"].ice_ul == 2 * ICE_UL["small"]
    assert v.drink.state is DrinkState.ASSEMBLING
    v.pick_ice("big")
    v.pick_bottle("gin")
    assert v.ice is None  # one thing in hand at a time
    v.pick_ice("big")
    assert v.close_shaker(0)
    with pytest.raises(InvalidTransition):
        v.add_ice("shaker", STRAINER_NS + CAP_NS)  # closed


def test_shaken_with_ice_strained_then_served(catalogue):
    v = new_visit(catalogue)
    gin = v.recipe.ingredients[0]
    v.pick_ice("small")
    v.add_ice("shaker", 0)
    now = pour(v, gin.ingredient_id, gin.volume_ul)
    now = shake(v, now, 6)
    (shaken,) = [e for e in v.drink.events if e.action is Technique.SHAKE]
    assert shaken.dilution_ul == v.vessels["shaker"].contents[WATER] > 0
    with pytest.raises(InvalidTransition):
        v.serve(now)  # nothing in the glass yet
    v.pick_source("shaker", now)
    assert v.shaker_top.cap.on is False and v.shaker_top.strainer.on  # the cap comes off
    with pytest.raises(InvalidTransition):
        v.aim("mixing_glass", now)  # strained into the glass only
    assert not v.start_pour(now)  # not aimed yet
    v.put_down()
    now = strain(v, now)
    glass, tin = v.vessels["glass"], v.vessels["shaker"]
    assert tin.total_ul == 0 and tin.ice_ul > 0  # the ice stayed behind
    assert glass.contents == {gin.ingredient_id: gin.volume_ul, WATER: shaken.dilution_ul}
    strained = [e for e in v.drink.events if e.action is Technique.STRAIN]
    assert {e.ingredient_id for e in strained} == {gin.ingredient_id, WATER}
    assert all(e.source_id == "shaker" and e.vessel_id == v.recipe.glass_id for e in strained)
    assert v.drink.additions == {gin.ingredient_id: gin.volume_ul}  # moved, not added again
    assert v.drink.dilution_ul == shaken.dilution_ul
    v.serve(now)
    assert v.drink.state is DrinkState.SERVED


def test_a_strained_shaker_closes_again(catalogue):
    v = new_visit(catalogue)
    now = pour(v, "gin", 30_000)
    now = shake(v, now, 1)
    v.pick_source("shaker", now)
    now += CAP_NS
    assert not v.shaker_top.is_closed(now) and v.close_shaker(now)  # just the cap again
    assert v.shaker_top.is_closed(now + CAP_NS) and v.source is None
    assert v.open_shaker(now + CAP_NS)
    assert v.shaker_top.is_open(now + 2 * CAP_NS + STRAINER_NS)


def test_in_the_bar_ice_from_the_well_then_a_strained_pour(new_app):
    """Down to the ice well, back up with the scoop, scoop into the mixing glass, pour gin,
    then strain it into the glass, drawing each step (placeholder art until supplied)."""
    app = new_app
    app.session = Session(language="en")
    app.go(Bar(app))
    app.frame([], 0)
    bar = app.scene
    glass_in_game(app)  # the coupe, from the rack (D031)

    def tap(name):
        at = bar.router.holds[name].center
        app.frame([E(pygame.MOUSEBUTTONDOWN, pos=at, button=1)], 0)
        app.frame([E(pygame.MOUSEBUTTONUP, pos=at, button=1)], 0)

    app.frame([E(pygame.KEYDOWN, key=pygame.K_DOWN, mod=0, unicode="", scancode=0)], VIEW_NS)
    app.frame([], 0)
    bar.draw(app.screen)  # the well's compartments, named
    tap("ice:small")
    assert bar.visit.ice == "small" and bar.view == SCENE  # back up with the scoop
    app.frame([], VIEW_NS)
    tap("vessel:mixing_glass")
    app.frame([], TIP_NS // 2)
    bar.draw(app.screen)  # the scoop tipping it in
    app.frame([], TIP_NS)
    assert bar.visit.vessels["mixing_glass"].ice_ul == ICE_UL["small"]
    assert bar.visit.ice is None  # the scoop went back
    tap("row:gin")
    assert bar.visit.bottle == "gin"
    tap("vessel:mixing_glass")
    app.frame([], S)
    at = bar.router.holds["pour"].center
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=at, button=1)], 0)
    app.frame([], S)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=at, button=1)], 0)
    bar.draw(app.screen)  # cubes in the gin
    click_away(app)
    app.frame([], S)
    tap("vessel:mixing_glass")
    assert bar.visit.source == "mixing_glass" and "click the glass" in bar.status_lines(0)[-1]
    tap("vessel:glass")
    app.frame([], S)
    at = bar.router.holds["pour"].center
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=at, button=1)], 0)
    app.frame([], S // 4)
    bar.draw(app.screen)  # tilted over the glass with its julep strainer, pouring
    app.frame([], S)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=at, button=1)], 0)
    assert bar.visit.vessels["glass"].contents == {"gin": 20_000}
    assert bar.visit.vessels["mixing_glass"].ice_ul == ICE_UL["small"]  # left behind


def test_tipped_ice_falls_piece_by_piece_onto_its_place(new_app):
    """In hand, the scoop carrying four small cubes follows the pointer, held by its handle;
    its end with the ice picks the vessel (not the pointer); clicked on the glass, it comes
    over from there; tipped, they leave it one by one and each
    falls onto its own place in the glass's heap, shown there once it lands; the scoop goes
    back (T017)."""
    app = new_app
    app.session = Session(language="en")
    app.go(Bar(app))
    app.frame([], 0)
    bar = app.scene
    glass_in_game(app)
    bar.visit.pick_ice("small")
    for point in ((300, 200), (700, 450)):  # it goes where the pointer goes
        app.frame([E(pygame.MOUSEMOTION, pos=point, rel=(0, 0), buttons=(0, 0, 0))], 0)
        hand = bar.in_hand("small")
        grip = TOOL_GRIP[SCOOP]
        pivot = app.assets.manifest.by_id[SCOOP].pivot
        assert hand == (point[0] - grip[0] + pivot[0], point[1] - grip[1] + pivot[1])
    bar.draw(app.screen)  # the scoop in hand, carrying it
    at = bar.router.holds["vessel:glass"].center
    tip = (at[0] + TOOL_TIP[SCOOP][0] - grip[0], at[1] + TOOL_TIP[SCOOP][1] - grip[1])
    glass = bar.vessel_rects()["glass"]
    assert glass.collidepoint(tip) and not glass.collidepoint(at)  # its end is over the glass
    app.frame([E(pygame.MOUSEMOTION, pos=at, rel=(0, 0), buttons=(0, 0, 0))], 0)
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=at, button=1)], 0)
    assert bar.jigger_pose(app.sim.sim_ns) == (bar.tip.hand, 0)  # from the hand, untilted
    app.frame([E(pygame.MOUSEBUTTONUP, pos=at, button=1)], REACH_NS + TILT_NS - 1)
    assert [f < 0 for f in bar.ice_falls(app.sim.sim_ns)] == [True] * 4  # all in the scoop
    app.frame([], TIP_HOLD_NS // 2 + 1)
    bar.draw(app.screen)  # some falling, some still in it
    falls = bar.ice_falls(app.sim.sim_ns)
    assert 0 < falls[0] < 1 and falls[-1] < 0
    cubes = [c for c in bar.ice_heap("glass")[0] if c[0] == "small"]
    assert len(cubes) == 4  # the heap already has their places
    app.frame([], TIP_HOLD_NS + ICE_FALL_NS)
    assert all(f >= 1 for f in bar.ice_falls(app.sim.sim_ns))  # all landed
    app.frame([], TIP_NS)
    assert bar.tip is None and bar.ice_falls(app.sim.sim_ns) == []


def test_ice_heaps_in_the_order_it_went_in(new_app):
    """Small cubes, then a big cube: the big one lies on top of them, not under them; the
    vessel keeps the order (T017)."""
    app = new_app
    app.session = Session(language="en")
    app.go(Bar(app))
    app.frame([], 0)
    bar, v = app.scene, app.scene.visit
    v.choose_glass("rocks")
    for kind in ("small", "big"):
        v.pick_ice(kind)
        assert v.add_ice("glass", 0)
    assert v.vessels["glass"].ice_order == ["small", "big"]
    cubes = bar.ice_heap("glass")[0]
    assert [k for k, _, _, _ in cubes] == ["small"] * 4 + ["big"]
    assert cubes[-1][2][1] < min(at[1] for k, _, at, _ in cubes[:-1])  # above them


def test_poured_over_ice_a_glass_shows_full_as_it_is_about_to_overflow(new_app):
    """The liquid fills the gaps in the ice first, then rises over it, so a glass packed
    with ice reaches its rim just as it would overflow (liquid + ice = capacity; T017B)."""
    assert wet_fraction(0, 30, 100, 0.5) == 0  # ice heaped to half the glass, 30% of it
    assert wet_fraction(10, 30, 100, 0.5) == pytest.approx(0.25)  # half its gaps
    assert wet_fraction(20, 30, 100, 0.5) == pytest.approx(0.5)  # up to the heap's top
    assert wet_fraction(70, 30, 100, 0.5) == pytest.approx(1)  # full
    assert wet_fraction(40, 0, 100, 0) == pytest.approx(0.4)  # no ice
    app = new_app
    app.session = Session(language="en")
    app.go(Bar(app))
    app.frame([], 0)
    bar, v = app.scene, app.scene.visit
    v.choose_glass("rocks")
    for _ in range(3):
        v.pick_ice("small")
        assert v.add_ice("glass", 0)
    glass = v.vessels["glass"]
    glass.fill("vodka", glass.room_ul)
    asset, rect = bar.vessel_art("glass")
    surface = bar._draw_contents(app.screen, bar.camera(), "glass", app.sim.sim_ns)
    assert (
        glass.total_ul < glass.capacity_ul
        and surface == rect.y + asset.surface[1] + asset.surface[3] / 2
    )


def test_a_tilted_vessels_liquid_lies_level():
    """The mixing glass tilted over the glass: its liquid fills its share of the turned
    outline from the lowest point up, with a level top (T017)."""
    square = [(0, 0), (10, 0), (10, 10), (0, 10)]
    assert _level(square, 0.25) == pytest.approx(7.5, abs=1e-3)
    diamond = [(0, -10), (10, 0), (0, 10), (-10, 0)]  # turned 45°: area 200
    assert _level(diamond, 0.5) == pytest.approx(0, abs=1e-3)
    assert _area(_below(diamond, 0)) == pytest.approx(100)
