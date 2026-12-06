"""T017 round 2 (D031): each drink starts with no glass; one is chosen at the work station,
whatever the recipe says, and changed only while it holds nothing; a garnish from its
container goes on the glass, once each, recorded on the drink, as is the glass it is served in.
The work station is laid out on the user's painting (bg_well)."""

import pygame
import pytest
from conftest import E, glass_on, pin, strain
from test_visit import S, new_visit, pour, shake

from bar_cadenza.app.main import load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.catalogue import Technique
from bar_cadenza.domain.encounter import InvalidTransition
from bar_cadenza.domain.session import Session
from bar_cadenza.scenes.shell import (
    FRIDGE,
    GARNISH_SPOTS,
    GLASS_SPOTS,
    RACK_GLASSES,
    SCENE,
    SHELF_SPANS,
    VIEW_NS,
    Bar,
)


@pytest.fixture(scope="module")
def catalogue():
    return load_catalogue(resource_root())


def test_a_drink_starts_with_no_glass_and_one_is_chosen_while_it_holds_nothing(catalogue):
    v = new_visit(catalogue, glass=False)
    assert v.glass_id is None and not v.can_pour_into("glass", 0)
    v.pick_bottle("gin")
    with pytest.raises(InvalidTransition):
        v.aim("glass", 0)
    v.pick_ice("small")
    with pytest.raises(InvalidTransition):
        v.add_ice("glass", 0)
    v.choose_glass("rocks")  # not the recipe's coupe: allowed, judged later (T019)
    glass = v.vessels["glass"]
    assert v.ice is None and (glass.vessel_id, glass.capacity_ul) == ("rocks", 300_000)
    v.choose_glass("coupe")  # still empty: changed
    with pytest.raises(ValueError):
        v.choose_glass("tankard")
    v.pick_bottle("gin")
    v.aim("glass", 0)
    v.start_pour(0)
    v.end_pour(S // 10)
    v.finish_pour(S // 10)
    with pytest.raises(InvalidTransition):  # it holds the drink
        v.choose_glass("rocks")


def test_a_garnish_goes_on_the_glass_up_to_three_times_and_the_served_drink_keeps_both(catalogue):
    v = new_visit(catalogue, glass=False)
    with pytest.raises(ValueError):
        v.pick_garnish("gin")  # not a garnish
    v.pick_garnish("lemon_twist")
    with pytest.raises(InvalidTransition):
        v.add_garnish("glass", 0)  # no glass yet
    glass_on(v)
    assert v.garnish is None  # choosing the glass put it down
    now = pour(v, "gin", 60_000)
    now = strain(v, shake(v, now, 3.5))
    v.pick_garnish("lemon_twist")
    with pytest.raises(InvalidTransition):
        v.add_garnish("shaker", now)
    assert v.add_garnish("glass", now) and v.garnish is None
    event = v.drink.events[-1]
    assert event.action is Technique.GARNISH and event.vessel_id == "coupe"
    for _ in range(2):  # up to 3 pieces of one (D054: "an extra twist, please")
        v.pick_garnish("lemon_twist")
        assert v.add_garnish("glass", now)
    v.pick_garnish("lemon_twist")
    assert not v.add_garnish("glass", now) and v.garnish == "lemon_twist"  # 3 on it already
    with pytest.raises(InvalidTransition):
        v.choose_glass("rocks")
    v.serve(now)
    assert v.drink.glass_id == "coupe" and v.drink.garnishes == ["lemon_twist"] * 3


def test_in_the_bar_the_glass_and_garnish_come_from_the_work_station(new_app):
    app = new_app
    app.session = Session(language="en")
    app.go(Bar(app))
    app.frame([], 0)
    bar = app.scene

    def tap(name, dt=0):
        at = bar.router.holds[name].center
        app.frame([E(pygame.MOUSEBUTTONDOWN, pos=at, button=1)], 0)
        app.frame([E(pygame.MOUSEBUTTONUP, pos=at, button=1)], dt)

    def at_station(name):
        app.frame([E(pygame.KEYDOWN, key=pygame.K_DOWN, mod=0, unicode="", scancode=0)], VIEW_NS)
        app.frame([], 0)
        bar.draw(app.screen)  # the rack's glasses and the garnish containers, named
        if name != "look":
            tap(name, VIEW_NS)
            app.frame([], 0)

    bar.draw(app.screen)  # no glass on the counter
    assert bar.tool_label("glass", 0) == app.t("bar.glass_spot")
    tap("vessel:glass")
    assert bar.notice == "bar.no_glass"
    at_station("garnish:lemon_twist")
    assert bar.visit.garnish == "lemon_twist" and bar.view == SCENE  # back up with it
    assert "Lemon twist" in bar.status_lines(0)[-1]
    tap("vessel:glass")
    assert bar.notice == "bar.no_glass" and bar.visit.garnish == "lemon_twist"
    at_station("glass:highball")
    assert bar.visit.glass_id == "highball" and bar.notice == "bar.glass_chosen"
    assert bar.view == SCENE and bar.visit.garnish is None
    at_station("garnish:lemon_twist")
    glass = bar.router.holds["vessel:glass"]
    rim = (glass.centerx, glass.top + 4)  # lower down drops it in (T017C)
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=rim, button=1)], 0)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=rim, button=1)], 0)
    assert bar.notice == "bar.garnished" and bar.visit.drink.garnishes == ["lemon_twist"]
    bar.draw(app.screen)  # the twist on the highball's rim
    at_station("fridge:right_fridge")  # the coupe is only in the fridge: click its door
    bar.draw(app.screen)  # the fridge's bottles and glasses, named
    tap("glass:coupe")
    assert bar.notice == "bar.glass_in_use" and bar.visit.glass_id == "highball"
    assert bar.view == FRIDGE
    pin(bar.visit)  # from the book (D057): Bee's Knees, as the card held before T033C
    card = [row for _, _, row, _, _ in bar._recipe_layout()]
    assert any("Lemon twist" in row for row in card)  # Bee's Knees: Shake · Coupe · Lemon twist
    app.frame([], S)


def test_every_garnish_and_glass_has_its_place_in_the_painting(catalogue):
    """The painting has six garnish compartments and, in its bottom row, the speed rack's bins
    and then two for the rocks and highball glasses (T017B): a garnish added beyond them would
    have nowhere to be taken from (one kept in a jar comes from there). Every glass is in the
    right fridge too (test_back_bar)."""
    jarred = {b.ingredient_id for b in catalogue.bottles.values()}
    garnishes = [i for i, d in catalogue.ingredients.items() if d.category == "garnish"]
    tray = [i for i in garnishes if i not in jarred]
    assert len(tray) <= len(GARNISH_SPOTS) and len(RACK_GLASSES) == len(GLASS_SPOTS)
    assert set(RACK_GLASSES) <= set(catalogue.glasses)
    left, right, _ = SHELF_SPANS["speed_rack"][0]
    rack = pygame.Rect(left, GLASS_SPOTS[0].y, right - left, GLASS_SPOTS[0].h)
    spots = GARNISH_SPOTS + GLASS_SPOTS + [rack]
    assert not any(a.colliderect(b) for i, a in enumerate(spots) for b in spots[i + 1 :])


@pytest.mark.parametrize("glass, see_through", [("mule_mug", False), ("highball", True)])
def test_a_cup_shows_its_drink_only_at_the_rim(new_app, glass, see_through):
    """T017B round 7: a cup (no inside outline in the manifest) is opaque: its ice is not
    drawn through it, its drink only in its rim's oval (shown once nearly full); a see-through
    glass draws both."""
    app = new_app
    app.session = Session(language="en")
    app.go(Bar(app))
    bar, v = app.scene, app.scene.visit
    drawn, brim = [], bar._brim
    bar._draw_ice = lambda dst, cam, vessel, now: drawn.append(("ice", vessel))
    bar._brim = lambda dst, cam, vessel, ul: (
        drawn.append((vessel, ul)) or brim(dst, cam, vessel, ul)
    )
    v.choose_glass(glass)
    v.pick_ice("small")
    v.add_ice("glass", 0)
    v.vessels["glass"].contents["ginger_beer"] = 300_000
    bar.draw(app.screen)
    assert (("ice", "glass") in drawn) is see_through
    assert (("glass", 300_000) in drawn) is not see_through
