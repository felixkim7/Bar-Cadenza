"""T017C (D033): garnish pieces dropped into a vessel and pressed with the muddler, each press
the pointer going down and back up; the blender's jar, a vessel whose ice turns to slush while
its switch is held, poured into the glass like a strained drink; a cocktail pick with
garnishes skewered on it, put in the glass. Judged on the pieces, the presses and the blend."""

import pygame
import pytest
from conftest import MS, glass_on, strain, strain_in_game
from test_bar_views import E, S, key, open_bar, tap
from test_evaluation import _drink, made, named
from test_visit import new_visit

from bar_cadenza.app.main import load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.catalogue import Technique
from bar_cadenza.domain.encounter import InvalidTransition
from bar_cadenza.scenes.shell import CLICK_NS, VIEW_NS
from bar_cadenza.systems.evaluation import evaluate
from bar_cadenza.systems.muddling import DEPTH, RISE, Muddle
from bar_cadenza.systems.pouring import POUR_RATE_UL_PER_S
from bar_cadenza.systems.visit import ON_A_PICK

PIECES = {"missing_piece", "pieces_off", "extra_piece", "not_muddled", "over_muddled"}


@pytest.fixture(scope="module")
def catalogue():
    return load_catalogue(resource_root())


def free_pour(visit, ingredient_id, amount_ul, vessel, now) -> int:
    """Pour straight from the bottle into `vessel`; returns the time after."""
    visit.pick_bottle(ingredient_id)
    visit.aim(vessel, now)
    visit.start_pour(now)
    now += amount_ul * S // POUR_RATE_UL_PER_S
    visit.end_pour(now)
    visit.finish_pour(now)
    return now


def presses(ys) -> int:
    muddle = Muddle((0, ys[0]), 0)
    for y in ys[1:]:
        muddle.move((0, y))
    return muddle.presses


def test_a_press_is_the_pointer_going_down_and_back_up():
    assert presses([300, 300 + DEPTH - 1, 300]) == 0  # not far enough down
    assert presses([300, 300 + DEPTH]) == 1
    # Down, not back up far enough, down again: still the one press.
    assert presses([300, 330, 330 - RISE + 1, 360]) == 1
    assert presses([300, 330, 330 - RISE, 330 - RISE + DEPTH]) == 2
    assert presses([300, *range(301, 400)]) == 1  # a slow drift down counts once
    # Every position counts, not frames: the same strokes, coarse or one px at a time.
    strokes = [300, 340] * 5 + [300]
    fine = [y for a, b in zip(strokes, strokes[1:]) for y in range(a, b, 1 if b > a else -1)]
    assert presses(strokes) == presses([*fine, 300]) == 5


def muddled(catalogue, recipe_id, pieces=(), pressed=0, extra=()):
    """`pieces` dropped into the recipe's glass and pressed `pressed` times, its ingredients
    poured in, served: the findings on the pieces, by kind."""
    v = new_visit(catalogue, glass=False)
    v.recipe_id = recipe_id
    glass_on(v)
    for g in [*pieces, *extra]:
        if v.garnish != g:
            v.pick_garnish(g)
        v.drop("glass", 0)
    if pressed:
        v.pick_muddler()
        assert v.start_muddle("glass", 0, (0, 300))
        for _ in range(pressed):
            v.muddle_move((0, 340))
            v.muddle_move((0, 300))
        event = v.end_muddle(S)
        assert (event.action, event.presses, event.vessel_id) == (
            Technique.MUDDLE,
            pressed,
            v.glass_id,
        )
        assert not v.muddler and v.vessels["glass"].pressed == pressed
    now = S
    for i in v.recipe.ingredients:
        now = free_pour(v, i.ingredient_id, i.volume_ul, "glass", now)
    v.serve(now)
    return {f.kind: f for f in v.evaluation.findings if f.kind in PIECES}


def test_muddled_pieces_are_judged_on_how_many_and_how_hard(catalogue):
    b = catalogue.balance
    assert muddled(catalogue, "mojito", ["mint_sprig"], 6) == {}  # as the recipe says
    found = muddled(catalogue, "mojito")
    assert found.keys() == {"missing_piece", "not_muddled"}
    assert found["missing_piece"].values == {"garnish": "mint_sprig", "n": 0, "need": 1}
    assert found["not_muddled"].points == 0  # unfinished, like an unshaken shaken drink
    found = muddled(catalogue, "mojito", ["mint_sprig"] * 3, 2, extra=["olive"])
    assert found.keys() == {"pieces_off", "extra_piece", "not_muddled"}
    assert found["pieces_off"].points == 2 * b.piece_off and found["pieces_off"].events
    assert found["extra_piece"].points == b.piece_off
    assert found["not_muddled"].values == {"n": 2, "need": b.min_muddle_presses}
    found = muddled(catalogue, "caipirinha", ["lime_wedge"] * 4, b.max_muddle_presses + 1)
    assert found.keys() == {"over_muddled"} and found["over_muddled"].points == b.over_muddled
    # A drink with nothing to muddle: a piece in it is extra, and not pressing it is fine.
    assert muddled(catalogue, "gin_and_tonic", extra=["lime_wedge"]).keys() == {"extra_piece"}


def test_pieces_drop_in_and_the_garnish_stays_in_hand(catalogue):
    v = new_visit(catalogue)
    v.pick_garnish("mint_sprig")
    v.drop("glass", 0)
    v.drop("glass", 0)
    assert v.garnish == "mint_sprig" and v.drink.dropped == ["mint_sprig"] * 2
    assert v.vessels["glass"].pieces == ["mint_sprig"] * 2
    assert v.drink.events[-1].action is Technique.DROP
    v.pick_garnish("mint_sprig")  # the same again: put back
    assert v.garnish is None
    v.pick_garnish("salt_rim")
    with pytest.raises(InvalidTransition):
        v.drop("glass", 0)  # a rim's coating goes only on the rim
    v.pick_garnish("olive")
    with pytest.raises(InvalidTransition):
        v.drop("jigger", 0)
    assert not v.start_muddle("glass", 0, (0, 0))  # no muddler in hand
    v.pick_muddler()
    assert not v.start_muddle("mixing_glass", 0, (0, 0))  # nothing in it to press
    assert not v.start_muddle("blender", 0, (0, 0))  # not where a muddler goes
    assert v.end_muddle(0) is None
    assert v.start_muddle("glass", 0, (0, 300)) and v.mixing
    assert v.end_muddle(S) is None and not v.muddler  # never pressed: nothing recorded
    assert v.drink.events[-1].action is Technique.DROP


def blender_with_ice(catalogue, recipe_id, scoops):
    """`scoops` of small cubes and the recipe's ingredients in the blender; returns the
    visit and the time after."""
    v = new_visit(catalogue, glass=False)
    v.recipe_id = recipe_id
    assert not v.start_blend(0)  # nothing in it
    for _ in range(scoops):
        v.pick_ice("small")
        assert v.add_ice("blender", 0)
    now = 0
    for i in v.recipe.ingredients:
        now = free_pour(v, i.ingredient_id, i.volume_ul, "blender", now)
    return v, now


def blend(v, now, seconds, step) -> int:
    assert v.start_blend(now) and v.mixing
    end = now + round(seconds * S)
    while now < end:
        now = min(now + step, end)
        v.update(now)
    v.end_blend(now)
    return now


def test_the_blenders_ice_turns_to_slush_while_its_switch_is_held(catalogue):
    """At any frame rate the same; its pieces pureed (still pieces the recipe does not call
    for); poured into the glass like a strained drink, its unblended ice left behind;
    blended as the recipe says, nothing to find on its blend."""
    blended = []
    for step in (S // 60, S // 7):
        v, now = blender_with_ice(catalogue, "pina_colada", 4)  # more ice than slush made
        jar = v.vessels["blender"]
        ice = jar.ice_ul
        v.pick_garnish("pineapple_wedge")
        v.drop("blender", now)
        v.put_down()
        now = blend(v, now, 12, step)
        event = v.drink.events[-1]
        assert event.action is Technique.BLEND and event.vessel_id == "blender"
        assert event.end_ms - event.start_ms == 12_000 and not jar.pieces
        assert 0 < event.dilution_ul == jar.contents["water"] == ice - jar.ice_ul
        blended.append(event.dilution_ul)
        now = strain(v, now, "blender")
        assert not jar.total_ul and jar.ice_ul  # its ice stays behind
        v.pick_garnish("pineapple_wedge")
        assert v.add_garnish("glass", now)
        v.serve(now)
        kinds = {f.kind for f in v.evaluation.findings if f.part == "craft"}
        assert not kinds & {"not_blended", "blended_instead", "not_mixed", "under_diluted"}
        assert kinds & PIECES == {"extra_piece"}  # the wedge: not in a Piña Colada's spec
    assert blended[0] == blended[1]


def test_blending_is_judged_against_the_recipes_method(catalogue):
    v, now = blender_with_ice(catalogue, "gin_and_tonic", 2)  # a built drink blended
    now = strain(v, blend(v, now, 5, S // 30), "blender")
    v.serve(now)
    assert "blended_instead" in {f.kind for f in v.evaluation.findings}
    recipe, order = catalogue.recipes["pina_colada"], named("pina_colada")
    for made_like, kind in (("dry_martini", "not_blended"), ("daiquiri", "shaken_instead")):
        events = [e for e in made(catalogue, made_like).events if e.action is not Technique.SERVE]
        result = evaluate(catalogue, recipe, _drink(events, "hurricane"), order)
        assert kind in {f.kind for f in result.findings}, made_like


def test_a_pick_takes_its_garnishes_into_the_glass(catalogue):
    v = new_visit(catalogue)
    with pytest.raises(ValueError):
        v.pick_pick("sword")
    with pytest.raises(InvalidTransition):
        v.skewer("olive")  # no pick in hand
    v.pick_pick("ball")
    assert v.skewer("olive") and v.skewer("cocktail_cherry")
    assert not v.skewer("salt_rim")  # a coating, not a piece
    assert v.skewer("lime_wedge") and len(v.skewered) == ON_A_PICK
    assert not v.skewer("olive")  # full
    v.pick_pick("ball")  # the same again: put back, with what was on it
    assert v.pick is None and v.skewered == []
    v.pick_pick("ring")
    assert not v.add_pick(0) and v.pick == "ring"  # nothing on it: still in hand
    v.skewer("olive")
    v.skewer("olive")
    assert v.add_pick(MS) and v.pick is None and v.skewered == []
    events = [e for e in v.drink.events if e.action is Technique.GARNISH]
    assert [(e.ingredient_id, e.pick, e.vessel_id) for e in events] == [
        ("olive", "ring", v.glass_id)
    ] * 2
    assert v.drink.garnishes == ["olive", "olive"]


def mouse(app, kind, at, dt=0):
    app.frame([E(kind, pos=at, button=1, rel=(0, 0), buttons=(1, 0, 0))], dt)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_in_the_bar_pieces_drop_in_and_are_muddled_and_a_pick_goes_in(new_app, lang):
    """Lower down the glass, a piece drops in; on its rim, it goes on the rim. The muddler
    held on the glass counts each stroke; a pick from the tray takes garnishes clicked."""
    app = new_app
    bar = open_bar(app, lang)
    v = bar.visit
    v.choose_glass("highball")
    key(app, pygame.K_DOWN, VIEW_NS)
    app.frame([], 0)
    tap(app, bar.router.holds["garnish:mint_sprig"].center)
    app.frame([], VIEW_NS)  # back up with it in hand
    glass = bar.router.holds["vessel:glass"]
    for _ in range(2):
        tap(app, (glass.centerx, glass.bottom - 10))
    assert bar.notice == "bar.dropped" and v.drink.dropped == ["mint_sprig"] * 2
    assert v.garnish == "mint_sprig"
    bar.draw(app.screen)  # the pieces on the glass's bottom
    tap(app, (glass.centerx, glass.top + 4))
    assert bar.notice == "bar.garnished" and v.drink.garnishes == ["mint_sprig"]
    tap(app, bar.router.holds["muddler"].center)
    assert v.muddler and bar.notice == "bar.muddler_picked"
    app.frame([], S // 2)
    bar.draw(app.screen)  # lifted, in hand
    at = bar.router.holds["vessel:glass"].center
    mouse(app, pygame.MOUSEBUTTONDOWN, at)
    assert v.muddling == "glass"
    for _ in range(5):
        mouse(app, pygame.MOUSEMOTION, (at[0], at[1] + 40), S // 10)
        mouse(app, pygame.MOUSEMOTION, at, S // 10)
        bar.draw(app.screen)
    assert any(app.t("bar.muddling", n=5) in line for line in bar.status_lines(0))
    mouse(app, pygame.MOUSEBUTTONUP, at)
    assert bar.notice == "bar.muddled" and v.vessels["glass"].pressed == 5 and not v.muddler
    app.frame([], S // 2)  # the view zooms back out
    bar.draw(app.screen)  # pressed flat
    key(app, pygame.K_DOWN, VIEW_NS)
    app.frame([], 0)
    tap(app, bar.router.holds["pick:ball"].center)
    assert v.pick == "ball"
    tap(app, bar.router.holds["garnish:lime_wedge"].center)
    assert bar.notice == "bar.skewered" and v.skewered == ["lime_wedge"]
    tap(app, bar.router.holds["garnish:salt_rim"].center)
    assert bar.notice == "bar.rim_only" and v.skewered == ["lime_wedge"]
    bar.draw(app.screen)  # the pick in hand, at the pointer
    key(app, pygame.K_UP, VIEW_NS)
    app.frame([], 0)
    tap(app, bar.router.holds["vessel:glass"].center)
    assert bar.notice == "bar.pick_placed" and v.drink.garnishes == ["mint_sprig", "lime_wedge"]
    assert v.drink.events[-1].pick == "ball"
    bar.draw(app.screen)  # leaning in the glass
    assert not app.assets.diagnostics


def test_in_the_bar_the_blender_blends_while_held_and_a_click_picks_it(new_app):
    app = new_app
    bar = open_bar(app, "en")
    v = bar.visit
    at = bar.router.holds["vessel:blender"].center
    tap(app, at)
    assert bar.notice == "bar.blender_empty"
    v.pick_ice("small")
    v.add_ice("blender", app.sim.sim_ns)
    tap(app, at)
    assert bar.notice == "bar.need_ingredient" and v.source is None  # only ice in it
    free_pour(v, "white_rum", 60_000, "blender", app.sim.sim_ns)
    app.frame([], S)  # the view zooms back out
    mouse(app, pygame.MOUSEBUTTONDOWN, at)
    app.frame([], CLICK_NS // 2)
    assert v.blend_ns is None  # a click so far
    for _ in range(30):
        app.frame([], S // 10)
    assert v.blend_ns is not None and bar.slush() > 0
    assert any("Blending" in line for line in bar.status_lines(app.sim.sim_ns))
    bar.draw(app.screen)  # the slush whirling
    mouse(app, pygame.MOUSEBUTTONUP, at)
    assert bar.notice == "bar.blended" and v.blend_ns is None
    event = v.drink.events[-1]
    assert event.action is Technique.BLEND
    assert 2_500 <= event.end_ms - event.start_ms <= 3_000  # from the hold past a click
    strain_in_game(app, "blender")  # a click picks it, the glass, hold to pour
    assert v.vessels["glass"].total_ul and v.vessels["blender"].ice_ul
    bar.draw(app.screen)
    assert not app.assets.diagnostics
