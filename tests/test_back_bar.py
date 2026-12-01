"""T017B (D030): turning round to the back bar and back, by Ctrl+←/→ or the arrows beside ↓,
from the counter or the work station; the fridges either side of the work station, opened by
a click on their door; a bottle from the back bar, the speed rack or a fridge is fetched to
the counter, pours as its ingredient and is drawn as itself; bottles.json is validated and
every bottle stands on its shelf, clear of the others, under the shelf above it in the user's
painting: between the panels, but the back bar's from end to end of each section, behind
them, pressed only where they leave it in sight (round 5)."""

import pygame
import pytest
from test_bar_views import E, S, key, open_bar, tap
from test_catalogue import build, examples, problems

from bar_cadenza.scenes.shell import (
    FIELD_RECT,
    FRIDGE,
    FRIDGE_GLASS_SHELVES,
    GLASS_SPOTS,
    JIGGER,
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
        ({"place": "right_fridge", "shelf": 1}, "the right_fridge has shelves 0 to 0"),
        ({"place": "fridge"}, "bottles[0] (rum_x).place"),
    ):
        found = problems(bottles(RUM | change))
        assert any(expected in p for p in found), found
    data = bottles(RUM | {"ingredient_id": "olive_x"})  # a garnish's is its jar
    ingredients = data["ingredients.json"]["ingredients"]
    olive = {"ingredient_id": "olive_x", "name": {"en": "Olive", "ko": "올리브"}}
    ingredients.append(ingredients[1] | olive | {"category": "garnish"})
    assert build(data).bottles["rum_x"].ingredient_id == "olive_x"


def test_every_bottle_stands_on_its_shelf_apart(new_app):
    bar, catalogue = open_bar(new_app), new_app.catalogue
    assert {b for spots in bar.shelves.values() for b in spots} == set(catalogue.bottles)
    buttons = bar.buttons.rects()  # they do not fold: no bottle behind them
    for place, spots in bar.shelves.items():
        hits = [hit for _, _, hit in spots.values()]
        area = SCREEN if place == "back_bar" else STAGE  # behind the panels, which fold
        for b, hit in zip(spots, hits):
            hit = hit.move(-(hit.x // SCREEN.w * SCREEN.w), 0)  # the back bar's right half
            assert area.contains(hit) and hit.bottom < FIELD_RECT.top, b
            assert hit.collidelist(buttons) == -1, b
        assert not any(a.colliderect(h) for i, a in enumerate(hits) for h in hits[i + 1 :]), place
    for shelf, (left, right, _) in enumerate(SHELF_SPANS["back_bar"]):  # from end to end
        here = [hit for b, (_, _, hit) in bar.shelves["back_bar"].items()
                if catalogue.bottles[b].shelf == shelf]  # fmt: skip
        assert (here[0].left, here[-1].right) == (left, right), shelf
    # On the paintings: within a shelf's section (the back bar's either side of its pillar),
    # under the shelf above (the back bar's lip ends 7 px below it, a fridge's 10) or, on the
    # top shelf, the back bar's cornice or a fridge's light.
    fridge = {255: 111, 405: 255 + 10, 557: 405 + 10}
    ceilings = {"back_bar": {215: 65, 371: 215 + 7, 534: 371 + 7}, LEFT_FRIDGE: fridge}
    for place, ceiling in (ceilings | {RIGHT_FRIDGE: fridge}).items():
        for b, (_, _, hit) in bar.shelves[place].items():
            left, right, base = SHELF_SPANS[place][catalogue.bottles[b].shelf]
            assert left <= hit.left and hit.right <= right and hit.top > ceiling[base], b
    assert all(hit.right <= GLASS_SPOTS[0].left for _, _, hit in bar.shelves["speed_rack"].values())
    # Every glass and cup in the right fridge's lower two shelves, at its bottles' scale.
    assert list(bar.fridge_glasses) == list(catalogue.glasses)
    glasses = [hit for _, _, hit in bar.fridge_glasses.values()]
    for g, hit in zip(catalogue.glasses, glasses):
        left, right, base = next(s for s in FRIDGE_GLASS_SHELVES if abs(hit.bottom - s[2]) <= 2)
        assert left <= hit.left and hit.right <= right and hit.top > fridge[base], g
        assert STAGE.contains(hit) and hit.bottom < FIELD_RECT.top, g
    assert not any(a.colliderect(g) for i, a in enumerate(glasses) for g in glasses[i + 1 :])
    assert {hit.bottom for hit in glasses} != {glasses[0].bottom}  # on both shelves
    for iid in catalogue.ingredients:  # every one can be taken: a bottle, a jar, the tray
        bottled = any(b.ingredient_id == iid for b in catalogue.bottles.values())
        assert bottled or iid in bar.garnish_spots, iid
    for b, d in catalogue.bottles.items():  # fetched to the counter: clear of its tools
        if catalogue.ingredients[d.ingredient_id].category == "garnish":
            continue  # a jar: its garnish is taken, the jar stays
        bar.spirit, bar.others = None, []
        bar._bring(b)
        tools = bar.tool_rects()
        del tools["blender"]  # it stands behind the bottles, pressed after them (T017C)
        hit = tools.pop(b)
        assert STAGE.contains(hit) and hit.bottom < FIELD_RECT.top, b
        assert hit.collidelist(list(tools.values())) == -1, b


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
    assert STAGE.contains(holds["shelf:hendricks_gin"])  # the left half; the right's off it
    assert "shelf:campari" not in holds
    assert "shelf:bombay_sapphire" not in holds  # behind the conversation: not through it
    click(app, "panel:transcript")  # folded, it is in sight
    assert bar.router.holds["shelf:bombay_sapphire"].left > bar.transcript_rect().right
    click(app, "panel:transcript")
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
    assert STAGE.contains(bar.router.holds["shelf:hendricks_gin"])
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
    assert set(bar.router.holds) >= {"look", "side:left", "shelf:giroux_grenadine", "glass:coupe"}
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
    """Round 4: the counter has no bottles of its own. An alcohol fetched to it stands where
    the house gin did (the one there goes back); anything else beside the shaker's cap, side
    by side, the longest there going back when there is no room. The recipe card's rows
    fetch the ingredient's bottle (the one on the counter, if there is one)."""
    app = new_app
    bar = open_bar(app)
    by_id = app.assets.manifest.by_id
    assert bar.counter_bottles() == {} and not any(h.startswith("shelf:") for h in bar.router.holds)
    jigger = bar.homes[JIGGER]
    bar.draw(app.screen)
    alone = pygame.image.tobytes(app.screen.subsurface(jigger), "RGB")
    down(app)
    bar.draw(app.screen)  # the speed rack and the fridge's door, named
    click(app, "shelf:smirnoff", VIEW_NS)
    assert bar.visit.bottle == "vodka" and bar.picked == bar.spirit == "smirnoff"
    assert bar.view == SCENE and "shelf:smirnoff" in bar.router.holds  # on the counter now
    bar.draw(app.screen)
    down(app)
    assert "shelf:smirnoff" not in bar.router.holds and "shelf:gordons" in bar.router.holds
    click(app, "fridge:right_fridge", VIEW_NS)
    click(app, "shelf:giroux_grenadine", VIEW_NS)
    assert bar.visit.bottle == "grenadine" and bar.others == ["giroux_grenadine"]
    assert bar.spirit == "smirnoff" and bar.view == SCENE and bar.down == bar.open == 0
    click(app, "row:lemon_juice")
    click(app, "row:honey_syrup")  # no room for three: the grenadine goes back
    assert bar.others == ["house_lemon_juice", "house_honey_syrup"]
    assert bar.visit.bottle == "honey_syrup" and bar.picked == "house_honey_syrup"
    stood = bar.counter_bottles()
    assert stood["house_lemon_juice"][2].right < stood["house_honey_syrup"][2].left
    bar.draw(app.screen)  # the jigger in its place, not where the last one fetched stands
    assert pygame.image.tobytes(app.screen.subsurface(jigger), "RGB") == alone  # (round 5)
    assert bar.tool_label("house_lemon_juice", 0) == "Fresh lemon juice"
    # Another gin from the back bar takes the alcohol's place; the card's gin is that one.
    ctrl(app, pygame.K_RIGHT, TURN_NS)
    click(app, "panel:transcript")  # Bombay is behind the conversation: folded
    click(app, "shelf:bombay_sapphire", TURN_NS)
    assert bar.turn == bar.facing == 0 and bar.spirit == "bombay_sapphire"
    assert bar._bottle_art("gin") is by_id["prop_bottle_bombay_sapphire_idle"]
    click(app, "row:gin")  # the gin in hand: put down, still on the counter
    assert bar.visit.bottle is None and bar.spirit == "bombay_sapphire"
    click(app, "shelf:bombay_sapphire")  # picked from the counter
    assert bar.visit.bottle == "gin" and bar.picked == "bombay_sapphire"
    ctrl(app, pygame.K_LEFT, TURN_NS)
    click(app, "shelf:campari", TURN_NS)  # back round the nearer way
    assert bar.turn == bar.facing == 0 and bar.visit.bottle == "campari"
    home = bar.counter_bottles()["campari"][1]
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


def test_a_garnish_jar_puts_its_garnish_in_hand_and_stays(new_app):
    """The cherries and olives in the right fridge, Tajín and the salt shaker on the back bar
    (T017B, T017C): a click takes the garnish in hand, back at the counter, and the jar stays.
    Those kept in a jar, and the coatings, are not in the work station's tray: its halves hold
    the rest, the picks the last (T017C)."""
    app = new_app
    bar = open_bar(app)
    down(app)
    click(app, "fridge:right_fridge", VIEW_NS)
    click(app, "shelf:mezzetta_olives", VIEW_NS)
    assert bar.visit.garnish == "olive" and bar.visit.bottle is None
    assert bar.counter_bottles() == {} and bar.view == SCENE and bar.down == bar.open == 0
    assert not {"olive", "cocktail_cherry", "tajin_rim", "salt_rim", "sugar_rim"} & set(
        bar.garnish_spots
    )
    assert len(bar.garnish_spots) == 9  # half compartments; the last half the picks' (T017C)
    glass = bar.router.holds["vessel:glass"]
    tap(app, (glass.centerx, glass.top + 4))  # on its rim: lower drops it in (T017C)
    assert bar.visit.drink.garnishes == ["olive"]
    bar.draw(app.screen)  # on the glass's rim
    ctrl(app, pygame.K_LEFT, TURN_NS)
    ctrl(app, pygame.K_LEFT, TURN_NS)  # the back bar's left half
    click(app, "shelf:tajin_clasico", TURN_NS)
    assert bar.visit.garnish == "tajin_rim" and bar.turn == bar.facing == 0
    tap(app, bar.router.holds["vessel:glass"].center)
    assert bar.visit.drink.garnishes == ["olive", "tajin_rim"]
    bar.draw(app.screen)  # the user's strip round the rim (round 6), under the olive
    ctrl(app, pygame.K_LEFT, TURN_NS)
    ctrl(app, pygame.K_LEFT, TURN_NS)
    click(app, "shelf:salt_shaker", TURN_NS)  # the salt rim, as the Tajín (T017C)
    assert bar.visit.garnish == "salt_rim" and bar.turn == bar.facing == 0
    tap(app, bar.router.holds["vessel:glass"].center)
    ctrl(app, pygame.K_LEFT, TURN_NS)
    ctrl(app, pygame.K_LEFT, TURN_NS)
    click(app, "shelf:sugar_shaker", TURN_NS)  # and the sugar rim from its dispenser
    assert bar.visit.garnish == "sugar_rim"
    tap(app, bar.router.holds["vessel:glass"].center)
    assert bar.visit.drink.garnishes == ["olive", "tajin_rim", "salt_rim", "sugar_rim"]
    bar.draw(app.screen)
    assert not app.assets.diagnostics


def test_shelf_bottles_are_resampled_once_at_their_size(new_app):
    bar = open_bar(new_app)
    for place in ("back_bar", "speed_rack", LEFT_FRIDGE):
        art, rect, _ = next(iter(bar.shelves[place].values()))
        scale = {"back_bar": 0.7, "speed_rack": 1, LEFT_FRIDGE: 0.6}[place]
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
