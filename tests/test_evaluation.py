"""T019: deterministic craft and taste-fit evaluation (systems/evaluation.py). Drinks are
built from recorded events, as the visit records them, and judged with the game's balance
data: a requested less sweet variant, several fitting recommendations, missing and extra
ingredients explained, and hidden preferences never costing points."""

import json

import pytest
from conftest import house

from bar_cadenza.app.main import load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.catalogue import (
    Adjustment,
    ContentError,
    Preferences,
    Technique,
    build_catalogue,
)
from bar_cadenza.domain.encounter import Drink, Order, Outcome, PreparationEvent
from bar_cadenza.systems.evaluation import evaluate, targets

T = Technique


@pytest.fixture(scope="module")
def catalogue():
    return load_catalogue(resource_root())


@pytest.fixture(scope="module")
def margot(catalogue):
    """Margot's order: a recommendation; she said gin, bright (citrus), not bitter."""
    script = catalogue.visits["margot_hale_first_visit"]
    return Order(order_id="o", encounter_id="e", kind="recommendation", revealed=script.revealed)


def named(recipe_id, *adjustments, revealed=Preferences()) -> Order:
    return Order(
        order_id="o",
        encounter_id="e",
        kind="named",
        recipe_id=recipe_id,
        revealed=revealed,
        adjustments=tuple(Adjustment(ingredient_id=i, volume_ul=ul) for i, ul in adjustments),
    )


def made(catalogue, recipe_id, volumes=None, garnish=True, glass=None, extra=()) -> Drink:
    """`recipe_id` made by the book: ice where it belongs, its pieces muddled, each ingredient
    poured into the shaker, the mixing glass, the blender or (built) the glass, shaken 6 s,
    stirred 20 s or blended 12 s with enough dilution, everything strained into the glass,
    topped, garnished and served. `volumes` changes
    what is poured (µl; 0 leaves it out); `extra` is more events, recorded before serving."""
    r = catalogue.recipes[recipe_id]
    glass = glass or r.glass_id
    amounts = {i.ingredient_id: i.volume_ul for i in r.ingredients} | (volumes or {})
    amounts = {iid: ul for iid, ul in amounts.items() if ul}
    mixed_in = {"shake": "shaker", "stir": "mixing_glass", "blend": "blender"}.get(r.method, glass)
    tops = {i.ingredient_id: amounts.pop(i.ingredient_id, 0) for i in r.ingredients if i.top}
    events = []
    for g, n in r.muddled.items():
        events += [dict(action=T.DROP, ingredient_id=g, vessel_id=mixed_in)] * n
    if r.muddled:
        events.append(dict(action=T.MUDDLE, vessel_id=mixed_in, presses=6))
    if r.ice in ("cubes", "crushed"):
        events.append(dict(action=T.ADD_ICE, ice="small", amount_ul=60_000, vessel_id=glass))
    if mixed_in != glass:
        events.append(dict(action=T.ADD_ICE, ice="small", amount_ul=60_000, vessel_id=mixed_in))
    for iid, ul in amounts.items():
        events.append(dict(action=T.MEASURE, ingredient_id=iid, amount_ul=ul, vessel_id=mixed_in))
    water = 0
    if T.SHAKE in r.steps:
        water = sum(amounts.values()) // 5
        events.append(dict(action=T.SHAKE, end_ms=6_000, intensity=0.5, dilution_ul=water))
    elif T.STIR in r.steps:
        water = sum(amounts.values()) * 15 // 100
        stir = dict(action=T.STIR, end_ms=20_000, vessel_id=mixed_in, rotations=30)
        events.append(stir | dict(dilution_ul=water))
    elif T.BLEND in r.steps:
        water = sum(amounts.values()) * 6 // 10
        blend = dict(action=T.BLEND, end_ms=12_000, vessel_id=mixed_in)
        events.append(blend | dict(dilution_ul=water))
    if mixed_in != glass:
        for iid, ul in (amounts | ({"water": water} if water else {})).items():
            strain = dict(action=T.STRAIN, ingredient_id=iid, amount_ul=ul, vessel_id=glass)
            events.append(strain | dict(source_id=mixed_in))
    for iid, ul in tops.items():
        if ul:
            events.append(dict(action=T.MEASURE, ingredient_id=iid, amount_ul=ul, vessel_id=glass))
    if garnish and r.garnish_id:
        events.append(dict(action=T.GARNISH, ingredient_id=r.garnish_id, vessel_id=glass))
    drink = Drink("d", glass_id=glass)
    for k, event in enumerate([*events, *extra, dict(action=T.SERVE)]):
        event = {"start_ms": 0, "end_ms": 0} | event
        drink.record(PreparationEvent(event_id=f"e{k + 1}", **event))
    return drink


def kinds(evaluation) -> list[str]:
    return [f.kind for f in evaluation.findings]


def accounted(evaluation) -> bool:
    """Every point lost is a finding."""
    lost = {p: sum(f.points for f in evaluation.findings if f.part == p) for p in ("craft", "fit")}
    return (evaluation.craft, evaluation.fit) == (
        max(0, 100 - lost["craft"]),
        max(0, 100 - lost["fit"]),
    )


def test_a_drink_made_by_the_book_scores_full_marks(catalogue, margot):
    for recipe_id in ("bees_knees", "gin_rickey"):
        result = evaluate(
            catalogue, catalogue.recipes[recipe_id], made(catalogue, recipe_id), margot
        )
        assert (result.craft, result.fit, result.outcome) == (100, 100, Outcome.PLEASED)
        assert result.findings == ()
    for recipe_id in ("manhattan", "old_fashioned", "daiquiri"):  # stirred, built, shaken
        recipe, order = catalogue.recipes[recipe_id], named(recipe_id)
        result = evaluate(catalogue, recipe, made(catalogue, recipe_id), order)
        assert (result.craft, result.fit, result.findings) == (100, 100, ())


def test_every_recipe_made_by_the_book_scores_full_marks(catalogue):
    """T040: each method family (shaken, stirred, built, built and stirred, blended; muddled
    and topped too), over the whole catalogue."""
    for recipe_id, recipe in catalogue.recipes.items():
        result = evaluate(catalogue, recipe, made(catalogue, recipe_id), named(recipe_id))
        assert (result.craft, result.fit, result.findings) == (100, 100, ()), recipe_id


def test_a_requested_less_sweet_variant_is_judged_against_what_was_asked(catalogue):
    recipe = catalogue.recipes["bees_knees"]
    less_sweet = named("bees_knees", ("honey_syrup", 15_000))
    assert targets(recipe)["honey_syrup"] == 22_500  # the card's: the house amount (D054)

    asked_for = made(catalogue, "bees_knees", {"honey_syrup": 15_000})
    result = evaluate(catalogue, recipe, asked_for, less_sweet)
    assert (result.craft, result.fit, result.findings) == (100, 100, ())

    house = made(catalogue, "bees_knees")  # the house 22.5 ml, though less was asked for
    result = evaluate(catalogue, recipe, house, less_sweet)
    (found,) = result.findings  # ignored: a fit finding only (D054), not craft's too
    assert (found.part, found.kind, found.points) == ("fit", "ignored_amount", 25)
    assert found.values == {"ingredient": "honey_syrup", "target": 15.0}
    assert result.craft == 100
    too_little = made(catalogue, "bees_knees", {"honey_syrup": 5_000})  # some third way
    (found,) = evaluate(catalogue, recipe, too_little, less_sweet).findings
    assert (found.kind, found.points) == ("under_asked", 27)  # 8 ml past the tolerance
    assert found.values == {"ingredient": "honey_syrup", "target": 15.0, "ml": 10.0}
    assert found.events == ("e4",)  # the honey's pour
    assert evaluate(catalogue, recipe, house, named("bees_knees")).findings == ()

    # an adjustment applies only to the drink named: another recipe is judged as it is
    daiquiri = catalogue.recipes["daiquiri"]
    other = evaluate(catalogue, daiquiri, made(catalogue, "daiquiri"), less_sweet)
    assert [f.kind for f in other.findings] == ["wrong_recipe"]


def test_any_recommendation_that_fits_what_she_said_is_accepted(catalogue, margot):
    fits = [
        r
        for r in house(catalogue).recipes
        if evaluate(catalogue, catalogue.recipes[r], made(catalogue, r), margot).fit >= 60
    ]
    assert fits == ["bees_knees", "dry_martini", "gin_rickey"]  # several right answers
    martini = evaluate(
        catalogue, catalogue.recipes["dry_martini"], made(catalogue, "dry_martini"), margot
    )
    assert kinds(martini) == ["no_liked_flavor"] and martini.fit == 85  # gin, but not bright
    daiquiri = evaluate(
        catalogue, catalogue.recipes["daiquiri"], made(catalogue, "daiquiri"), margot
    )
    assert daiquiri.outcome is Outcome.POOR_FIT and kinds(daiquiri) == ["missing_spirit"]
    assert daiquiri.findings[0].values == {"spirits": ("gin",)}
    negroni = evaluate(catalogue, catalogue.recipes["negroni"], made(catalogue, "negroni"), margot)
    assert kinds(negroni) == ["disliked", "no_liked_flavor"]
    assert negroni.findings[0].values == {"flavor": "bitter"}
    assert negroni.outcome is Outcome.POOR_FIT  # bitter, though it has gin


def test_missing_and_extra_ingredients_are_explained(catalogue, margot):
    recipe = catalogue.recipes["bees_knees"]
    missing = made(catalogue, "bees_knees", {"honey_syrup": 0})
    result = evaluate(catalogue, recipe, missing, margot)
    assert result.outcome is Outcome.UNFINISHED and kinds(result) == ["missing"]
    assert result.findings[0].values["ingredient"] == "honey_syrup"

    splash = dict(action=T.MEASURE, ingredient_id="campari", amount_ul=10_000, vessel_id="coupe")
    bitter = made(catalogue, "bees_knees", extra=[splash])
    result = evaluate(catalogue, recipe, bitter, margot)
    assert kinds(result) == ["extra", "disliked"]  # off the recipe, and she said not bitter
    extra, disliked = result.findings
    assert (extra.points, extra.values) == (10, {"ingredient": "campari", "ml": 10.0})
    assert extra.events == disliked.events == ("e11",)  # the Campari's pour is the evidence
    assert result.outcome is Outcome.POOR_FIT and accounted(result)

    gin_named = named("bees_knees", ("honey_syrup", 0))  # "no honey, please"
    result = evaluate(catalogue, recipe, made(catalogue, "bees_knees"), gin_named)
    assert kinds(result) == ["ignored_without"] and result.findings[0].points == 25  # D054
    some = made(catalogue, "bees_knees", {"honey_syrup": 11_000})  # some, not the house's
    result = evaluate(catalogue, recipe, some, gin_named)
    assert kinds(result) == ["left_out"] and result.findings[0].points == 11


def test_hidden_preferences_never_cost_points(catalogue):
    """Margot's profile dislikes bitter, but if the player never learned that, a bitter
    drink loses nothing for it."""
    assert "bitter" in catalogue.characters["margot_hale"].preferences.dislikes
    unknown = Order(order_id="o", encounter_id="e", kind="recommendation")
    result = evaluate(catalogue, catalogue.recipes["negroni"], made(catalogue, "negroni"), unknown)
    assert (result.fit, result.findings, result.outcome) == (100, (), Outcome.PLEASED)


def test_sloppy_work_is_named_and_costs_craft_points(catalogue):
    recipe, order = catalogue.recipes["bees_knees"], named("bees_knees")
    spill = dict(action=T.MEASURE, ingredient_id="gin", amount_ul=0, spilled_ul=12_000)
    rim = dict(action=T.GARNISH, ingredient_id="lime_wedge", vessel_id="rocks")
    sloppy = made(
        catalogue,
        "bees_knees",
        garnish=False,
        glass="rocks",
        extra=[spill | dict(vessel_id="shaker"), rim],
    )
    result = evaluate(catalogue, recipe, sloppy, order)
    found = {f.kind: f.points for f in result.findings}
    assert found == {
        "spilled": 5,  # (12 - 2) × 0.5
        "wrong_glass": 5,
        "missing_garnish": 5,
        "wrong_garnish": 3,
    }
    assert result.craft == 82 and result.outcome is Outcome.PLEASED and accounted(result)


def test_how_it_was_mixed_iced_and_strained_counts(catalogue):
    recipe, order = catalogue.recipes["bees_knees"], named("bees_knees")
    stirred = made(catalogue, "dry_martini", {"dry_vermouth": 0, "orange_bitters": 0})
    events = [e for e in stirred.events if e.action is not T.SERVE]  # gin, stirred
    result = evaluate(catalogue, recipe, _drink(events, "coupe"), order)
    assert {"stirred_instead", "missing"} <= set(kinds(result))

    # shaken a stirred drink; shaken without ice; ice left in a drink served up
    no_ice = [e for e in made(catalogue, "manhattan").events if e.action is not T.ADD_ICE]
    shaken = [
        e.model_copy(update={"action": T.SHAKE, "vessel_id": None, "dilution_ul": 0})
        if e.action is T.STIR
        else e
        for e in no_ice
    ]
    shaken = [e.model_copy(update={"source_id": "shaker"}) if e.source_id else e for e in shaken]
    shaken = [
        e.model_copy(update={"vessel_id": "shaker"}) if e.vessel_id == "mixing_glass" else e
        for e in shaken
    ]
    ice = PreparationEvent(
        event_id="ice",
        action=T.ADD_ICE,
        start_ms=0,
        end_ms=0,
        ice="small",
        amount_ul=60_000,
        vessel_id="coupe",
    )
    result = evaluate(
        catalogue,
        catalogue.recipes["manhattan"],
        _drink([*shaken, ice], "coupe"),
        named("manhattan"),
    )
    assert {"shaken_instead", "no_ice", "ice_served_up"} <= set(kinds(result))

    # half of it never left the shaker; barely shaken
    half = [e for e in made(catalogue, "bees_knees").events if e.action is not T.STRAIN]
    result = evaluate(catalogue, recipe, _drink(half, "coupe"), order)
    left = next(f for f in result.findings if f.kind == "left_behind")
    assert left.values == {"vessel": "shaker", "ml": 126.0} and left.points == 10
    brief = [e.model_copy(update={"end_ms": 2_000}) if e.action is T.SHAKE else e for e in half]
    assert evaluate(catalogue, recipe, _drink(brief, "coupe"), order).outcome is Outcome.UNFINISHED

    # built on the rocks with no ice in the glass
    built = made(catalogue, "old_fashioned").events
    rocks = [
        e.model_copy(update={"dilution_ul": 0}) if e.action is T.STIR else e  # nothing melts
        for e in built
        if e.action is not T.ADD_ICE
    ]
    result = evaluate(
        catalogue,
        catalogue.recipes["old_fashioned"],
        _drink(rocks, "rocks"),
        named("old_fashioned"),
    )
    assert {"no_ice_in_glass", "no_ice"} <= set(kinds(result))


def test_a_named_order_needs_the_drink_named_and_badly_made_is_its_own_reaction(catalogue):
    result = evaluate(
        catalogue, catalogue.recipes["daiquiri"], made(catalogue, "daiquiri"), named("bees_knees")
    )
    assert kinds(result) == ["wrong_recipe"] and result.outcome is Outcome.POOR_FIT
    assert result.findings[0].values == {"recipe": "daiquiri", "ordered": "bees_knees"}

    avoid = named("bees_knees", revealed=Preferences(avoid=("honey_syrup",)))
    result = evaluate(
        catalogue, catalogue.recipes["bees_knees"], made(catalogue, "bees_knees"), avoid
    )
    assert kinds(result) == ["avoided"] and result.fit == 40

    way_off = {"gin": 20_000, "lemon_juice": 60_000, "honey_syrup": 60_000}
    result = evaluate(
        catalogue,
        catalogue.recipes["bees_knees"],
        made(catalogue, "bees_knees", way_off, garnish=False),
        named("bees_knees"),
    )
    assert result.craft < 60 <= result.fit and result.outcome is Outcome.POORLY_MADE
    assert accounted(result)
    again = evaluate(
        catalogue,
        catalogue.recipes["bees_knees"],
        made(catalogue, "bees_knees", way_off, garnish=False),
        named("bees_knees"),
    )
    assert again == result  # the same drink always scores the same


def test_balance_data_is_validated_and_needed_once(catalogue):
    balance = catalogue.balance.model_dump()
    files = {"a.json": json.dumps({"schema_version": 1, "balance": balance})}
    assert build_catalogue(files).balance == catalogue.balance
    with pytest.raises(ContentError, match="b.json: duplicate balance, also in a.json"):
        build_catalogue(files | {"b.json": files["a.json"]})
    with pytest.raises(ContentError, match="pass_mark"):
        build_catalogue(
            {"a.json": json.dumps({"schema_version": 1, "balance": balance | {"pass_mark": 101}})}
        )


def _drink(events, glass) -> Drink:
    drink = Drink("d", glass_id=glass)
    for k, event in enumerate(events):
        drink.record(event.model_copy(update={"event_id": f"x{k}"}))
    drink.record(PreparationEvent(event_id="serve", action=T.SERVE, start_ms=0, end_ms=0))
    return drink
