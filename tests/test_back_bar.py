"""T017B (D030): turning round to the back bar and back, by Ctrl+←/→ or the arrows beside ↓,
from the counter or the work station; the fridges either side of the work station, opened by
a click on their door; a bottle from the back bar, the speed rack or a fridge is fetched to
the counter, pours as its ingredient and is drawn as itself; bottles.json is validated and
every bottle stands on its shelf between the panels, clear of the others, under the shelf
above it in the user's painting."""

import pygame
import pytest
from test_bar_views import E, S, key, open_bar, tap
from test_catalogue import build, examples, problems

from bar_cadenza.scenes.shell import (
    FIELD_RECT,
    FRIDGE,
    GLASS_SPOTS,
    LEFT_FRIDGE,
    RIGHT_FRIDGE,
    SCENE,
    SHELF_SPANS,
    STAGE,
    TURN_LEFT,
    TURN_NS,
    TURN_RIGHT,
    VIEW_NS,
    WELL,
)
from bar_cadenza.ui.bar_view import SCREEN


def ctrl(app, k, dt=0):
    """Ctrl+`k`, the game advanced `dt`, then a frame for the holds to catch up."""
    app.frame([E(pygame.KEYDOWN, key=k, mod=pygame.KMOD_CTRL, unicode="", scancode=0)], dt)
    app.frame([], 0)


def click(app, name, dt=0):
    """Click the hold `name`, the game advanced `dt`, then a frame for the holds."""
    tap(app, app.scene.router.holds[name].center)
    app.frame([], dt)
    app.frame([], 0)


def down(app):
    key(app, pygame.K_DOWN, VIEW_NS)
    app.frame([], 0)


def bottles(*records):
    data = examples()
    data["bottles.json"] = {"schema_version": 1, "example_only": True, "bottles": list(records)}
    return data


RUM = {"bottle_id": "rum_x", "ingredient_id": "white_rum", "asset_id": "x", "place": "back_bar"}


def test_a_bottle_names_its_ingredient_and_a_shelf_of_its_place():
    assert build(bottles(RUM | {"shelf": 11})).bottles["rum_x"].shelf == 11
    for change, expected in (
        ({"ingredient_id": "gin"}, "bottle 'rum_x': unknown ingredient 'gin'"),
        ({"shelf": 12}, "the back_bar has shelves 0 to 11"),
        ({"place": "speed_rack", "shelf": 1}, "the speed_rack has shelves 0 to 0"),
        ({"place": "right_fridge", "shelf": 2}, "the right_fridge has shelves 0 to 1"),
        ({"place": "fridge"}, "bottles[0] (rum_x).place"),
    ):
        found = problems(bottles(RUM | change))
        assert any(expected in p for p in found), found
    data = bottles(RUM | {"ingredient_id": "lime_juice"})
    data["ingredients.json"]["ingredients"][1]["category"] = "garnish"
    assert any("'lime_juice' is a garnish" in p for p in problems(data))


def test_every_bottle_stands_on_its_shelf_between_the_panels_apart(new_app):
    bar, catalogue = open_bar(new_app), new_app.catalogue
    assert {b for spots in bar.shelves.values() for b in spots} == set(catalogue.bottles)
    for place, spots in bar.shelves.items():
        hits = [hit for _, _, hit in spots.values()]
        for b, hit in zip(spots, hits):
            half = hit.x // SCREEN.w * SCREEN.w  # the back bar's right half
            assert STAGE.contains(hit.move(-half, 0)) and hit.bottom < FIELD_RECT.top, b
        assert not any(a.colliderect(h) for i, a in enumerate(hits) for h in hits[i + 1 :]), place
    # On the painting: within a shelf's section, either side of its pillar, and under the
    # shelf above (its lip ends 7 px below the shelf; the top shelf is under the cornice).
    for b, (_, _, hit) in bar.shelves["back_bar"].items():
        left, right, base = SHELF_SPANS["back_bar"][catalogue.bottles[b].shelf]
        ceiling = {215: 65, 371: 215 + 7, 534: 371 + 7}[base]
        assert left <= hit.left and hit.right <= right and hit.top > ceiling, b
    assert all(hit.right <= GLASS_SPOTS[0].left for _, _, hit in bar.shelves["speed_rack"].values())
    glasses = list(bar.fridge_glasses.values())
    assert all(STAGE.contains(g) for g in glasses)
    assert not any(a.colliderect(g) for i, a in enumerate(glasses) for g in glasses[i + 1 :])
    for iid, d in catalogue.ingredients.items():  # every one can be poured, from somewhere
        poured = d.asset_id or any(b.ingredient_id == iid for b in catalogue.bottles.values())
        assert d.category == "garnish" or poured, iid
    for b in catalogue.bottles:  # fetched to the counter: clear of its tools, between panels
        bar.fetched = b
        tools = bar.tool_rects()
        fetched = tools.pop("fetched")
        assert STAGE.contains(fetched) and fetched.bottom < FIELD_RECT.top, b
        assert fetched.collidelist(list(tools.values())) == -1, b


def test_turning_round_to_the_back_bar_and_back(new_app):
    app = new_app
    bar = open_bar(app)
    assert {"look", "side:left", "side:right", "vessel:glass"} <= set(bar.router.holds)
    ctrl(app, pygame.K_RIGHT, TURN_NS // 2)
    assert 0 < bar.turn < 1  # nothing to press on the way round
    assert not any(k.startswith(("shelf:", "vessel:", "bottle:")) for k in bar.router.holds)
    app.frame([], TURN_NS)
    app.frame([], 0)
    holds = bar.router.holds
    assert bar.turn == bar.facing == 1 and "look" not in holds and "vessel:glass" not in holds
    assert STAGE.contains(holds["shelf:bombay_sapphire"])  # the left half; the right's off it
    assert not SCREEN.colliderect(holds["shelf:campari"])
    key(app, pygame.K_DOWN, VIEW_NS)  # nothing below the back bar
    assert bar.view == SCENE and bar.down == 0
    ctrl(app, pygame.K_RIGHT, TURN_NS)
    assert bar.turn == 2 and STAGE.contains(bar.router.holds["shelf:campari"])
    ctrl(app, pygame.K_RIGHT, TURN_NS)  # round again to the counter
    assert bar.turn == bar.facing == 0 and "vessel:glass" in bar.router.holds
    ctrl(app, pygame.K_LEFT, TURN_NS)  # the other way: the back bar's right half
    assert bar.turn == bar.facing == 2
    bar.draw(app.screen)
    tap(app, TURN_RIGHT.center)
    app.frame([], TURN_NS)
    app.frame([], 0)
    assert bar.turn == bar.facing == 0 and "look" in bar.router.holds
    # From the work station too: the view comes level as it turns, and back down after.
    down(app)
    assert bar.view == WELL and {"side:left", "side:right"} <= set(bar.router.holds)
    ctrl(app, pygame.K_RIGHT, TURN_NS)
    assert bar.turn == bar.facing == 1 and bar.down == 0
    assert STAGE.contains(bar.router.holds["shelf:bombay_sapphire"])
    assert "ice:small" not in bar.router.holds
    ctrl(app, pygame.K_LEFT, TURN_NS)
    assert bar.turn == bar.facing == 0 and bar.view == WELL and bar.down == 1
    assert "ice:small" in bar.router.holds


def test_the_fridges_open_by_their_door_and_close_toward_the_work_station(new_app):
    app = new_app
    bar = open_bar(app)
    down(app)
    assert "fridge:right_fridge" in bar.router.holds  # the left one is under the conversation
    assert "fridge:left_fridge" not in bar.router.holds
    click(app, "fridge:right_fridge", VIEW_NS)
    assert bar.view == FRIDGE and bar.fridge == RIGHT_FRIDGE and bar.camera().view.x == SCREEN.w
    assert set(bar.router.holds) >= {"look", "side:left", "shelf:red_bull", "glass:coupe"}
    assert "side:right" not in bar.router.holds and "shelf:simply_orange" not in bar.router.holds
    bar.draw(app.screen)
    ctrl(app, pygame.K_RIGHT, VIEW_NS)  # away from the work station: nothing
    assert bar.view == FRIDGE and bar.facing == 0
    ctrl(app, pygame.K_LEFT, VIEW_NS)
    assert bar.view == WELL and bar.open == 0
    click(app, "panel:transcript")  # shrunk, the conversation shows the left fridge's door
    click(app, "fridge:left_fridge", VIEW_NS)
    assert bar.view == FRIDGE and bar.fridge == LEFT_FRIDGE and bar.camera().view.x == -SCREEN.w
    assert "shelf:martinellis_apple" in bar.router.holds and "glass:coupe" not in bar.router.holds
    assert bar.router.holds["side:right"] == TURN_RIGHT and "side:left" not in bar.router.holds
    bar.draw(app.screen)
    tap(app, TURN_RIGHT.center)
    app.frame([], VIEW_NS)
    assert bar.view == WELL and bar.open == 0
    click(app, "fridge:left_fridge", VIEW_NS)
    key(app, pygame.K_UP, VIEW_NS)  # straight up to the counter
    assert bar.view == SCENE and bar.down == bar.open == 0


def test_a_bottle_from_away_is_fetched_to_the_counter_and_poured_as_itself(new_app):
    app = new_app
    bar = open_bar(app)
    by_id = app.assets.manifest.by_id
    down(app)
    bar.draw(app.screen)  # the speed rack and the fridge's door, named
    click(app, "shelf:smirnoff", VIEW_NS)
    assert bar.visit.bottle == "vodka" and bar.picked == bar.fetched == "smirnoff"
    assert bar.view == SCENE and "shelf:smirnoff" in bar.router.holds  # on the counter now
    bar.draw(app.screen)
    down(app)
    assert "shelf:smirnoff" not in bar.router.holds and "shelf:gordons" in bar.router.holds
    click(app, "fridge:right_fridge", VIEW_NS)
    click(app, "shelf:red_bull", VIEW_NS)
    assert bar.visit.bottle == "energy_drink" and bar.fetched == "red_bull"
    assert bar.view == SCENE and bar.down == bar.open == 0
    down(app)
    assert "shelf:smirnoff" in bar.router.holds  # back in the rack
    key(app, pygame.K_UP, VIEW_NS)
    # Another gin from the back bar: that one is poured, as itself; the counter's own still
    # picks the counter's, with the fetched one left standing.
    ctrl(app, pygame.K_RIGHT, TURN_NS)
    click(app, "shelf:bombay_sapphire", TURN_NS)
    assert bar.turn == bar.facing == 0 and bar.fetched == "bombay_sapphire"
    assert (
        bar.visit.bottle == "gin"
        and bar._bottle_art("gin") is by_id["prop_bottle_bombay_sapphire_idle"]
    )
    click(app, "bottle:gin")
    assert bar.visit.bottle == "gin" and bar.picked is None and bar.fetched == "bombay_sapphire"
    assert bar._bottle_art("gin") is by_id["prop_bottle_tanqueray_no_ten_idle"]
    bar.draw(app.screen)
    assert bar.tool_label("fetched", 0) == "Gin"
    click(app, "shelf:bombay_sapphire")  # the fetched one, on the counter
    assert bar.visit.bottle == "gin" and bar.picked == "bombay_sapphire"
    ctrl(app, pygame.K_LEFT, TURN_NS)
    click(app, "shelf:campari", TURN_NS)  # back round the nearer way
    assert bar.turn == bar.facing == 0 and bar.visit.bottle == "campari"
    home = bar._fetched()[1]
    tap(app, bar.router.holds["vessel:jigger"].center)
    mouth, _ = bar.bottle_pose()  # it comes over from where it stands
    pivot = by_id["prop_bottle_campari_idle"].pivot
    assert mouth == (home.x + pivot[0], home.y + pivot[1])
    app.frame([], S)
    ctrl(app, pygame.K_RIGHT)  # hands busy: no turning round mid-pour
    assert bar.facing == 0 and bar.notice == "bar.hands_busy"
    bar.draw(app.screen)  # Campari's own bottle, tilted over the jigger
    pour = bar.router.holds["pour"].center
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=pour, button=1)], 0)
    app.frame([], S // 2)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=pour, button=1)], 0)
    assert bar.visit.vessels["jigger"].contents.get("campari")


def test_shelf_bottles_are_resampled_once_at_their_size(new_app):
    bar = open_bar(new_app)
    for place in ("back_bar", "speed_rack", LEFT_FRIDGE):
        art, rect, _ = next(iter(bar.shelves[place].values()))
        scale = {"back_bar": 0.7, "speed_rack": 0.75, LEFT_FRIDGE: 0.7}[place]
        assert new_app.assets.image(art.asset_id, scale).get_size() == rect.size


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_turning_and_fridge_names_fit(new_app, lang):
    app = new_app
    open_bar(app, lang)
    names = [app.t(k) for k in ("bar.turn_left", "bar.turn_right")]
    names += [app.t("bar.fridge_close", arrow=k) for k in "←→"]
    for name in names:  # centred on an arrow, inside the stage
        assert app.small_font.size(name)[0] < (
            STAGE.width - 2 * abs(TURN_LEFT.centerx - STAGE.centerx)
        ), name
