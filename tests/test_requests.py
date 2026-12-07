"""T033B (D046, D054): what a guest asks of their named drink, judged once each. Round 1: made
as asked scores as made by the book; made the house way is one fit finding (25); made some
third way is craft's usual finding against what was asked (at most 30 for an amount); requests
that do not fit the recipe are refused, and so are a script's at startup. Round 2: a script's
line asks as it is said, never shown before the drink is judged; up to 3 pieces of a garnish.
Round 3: live (and mock) requests, offered in code, checked on both sides, followed by the bar
only when it can, and never sent to a game that does not take them (the released package)."""

import dataclasses
import json
import shutil

import pytest
from conftest import glass_on, strain
from pydantic import ValidationError
from test_evaluation import made
from test_results import click
from test_visit import pour, send, shake, talk

from bar_cadenza.ai.client import accept, build_request
from bar_cadenza.ai.dialogue import AIError, DialogueReply
from bar_cadenza.ai.mock import mock_backend
from bar_cadenza.ai.server import assemble, parse_reply
from bar_cadenza.app.main import StartupError, load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.catalogue import Adjustment
from bar_cadenza.domain.catalogue import Technique as T
from bar_cadenza.domain.encounter import Order, Outcome
from bar_cadenza.scenes.shell import Bar, Results, finding_text, recipe_lines
from bar_cadenza.systems.evaluation import evaluate
from bar_cadenza.systems.progression import Progress, Unlocks
from bar_cadenza.systems.requests import offered, problems
from bar_cadenza.systems.visit import GARNISH_PIECES, Visit

ROOT = resource_root()


@pytest.fixture(scope="module")
def catalogue():
    return load_catalogue(ROOT)


def asking(recipe_id: str, *asks: dict) -> Order:
    return Order(
        order_id="o",
        encounter_id="e",
        kind="named",
        recipe_id=recipe_id,
        adjustments=tuple(Adjustment(**a) for a in asks),
    )


def judged(catalogue, recipe_id: str, drink, *asks: dict):
    return evaluate(catalogue, catalogue.recipes[recipe_id], drink, asking(recipe_id, *asks))


def found(evaluation) -> list[tuple]:
    return [(f.part, f.kind, f.points) for f in evaluation.findings]


def variant(catalogue, recipe_id: str, **update):
    """The catalogue with `recipe_id` changed: to make a drink another way with `made`."""
    recipe = catalogue.recipes[recipe_id].model_copy(update=update)
    return dataclasses.replace(catalogue, recipes={**catalogue.recipes, recipe_id: recipe})


def garnish(g: str, glass: str = "mule_mug") -> dict:
    return dict(action=T.GARNISH, ingredient_id=g, vessel_id=glass)


def poured(iid: str, ul: int, glass: str) -> dict:
    return dict(action=T.MEASURE, ingredient_id=iid, amount_ul=ul, vessel_id=glass)


MORE_LIME = {"way": "more", "ingredient_id": "lime_juice"}  # the Daiquiri's 25 ml
LESS_SYRUP = {"way": "less", "ingredient_id": "simple_syrup"}  # its 15 ml
NO_SYRUP = {"way": "without", "ingredient_id": "simple_syrup"}
STIRRED = {"kind": "method", "way": "stir"}
ROCKS = {"kind": "ice", "way": "rocks"}
UP = {"kind": "ice", "way": "up"}
NO_GARNISH = {"kind": "garnish", "way": "without"}
EXTRA = {"kind": "garnish", "way": "extra"}
LEMON = {"kind": "garnish", "way": "another", "ingredient_id": "lemon_wedge"}
SODA = {"kind": "addition", "way": "splash", "ingredient_id": "soda_water"}
BITTERS = {"kind": "addition", "way": "dash", "ingredient_id": "orange_bitters"}
STIR_STEPS = (T.MEASURE, T.ADD_ICE, T.STIR, T.STRAIN, T.SERVE)
BLEND_STEPS = (T.MEASURE, T.BLEND, T.SERVE)


def as_asked(catalogue, kind: str):
    """(recipe, request, the drink made as asked) for each kind of request."""
    c = catalogue
    return {
        "more": ("daiquiri", MORE_LIME, made(c, "daiquiri", {"lime_juice": 43_750})),
        "less": ("daiquiri", LESS_SYRUP, made(c, "daiquiri", {"simple_syrup": 9_000})),
        "without": ("daiquiri", NO_SYRUP, made(c, "daiquiri", {"simple_syrup": 0})),
        "stirred": (
            "daiquiri",
            STIRRED,
            made(variant(c, "daiquiri", method="stir", steps=STIR_STEPS), "daiquiri"),
        ),
        "rocks": (
            "daiquiri",
            ROCKS,  # in a rocks glass: an ice request leaves the glass to the bartender
            made(
                c,
                "daiquiri",
                glass="rocks",
                extra=(dict(action=T.ADD_ICE, ice="big", amount_ul=30_000, vessel_id="rocks"),),
            ),
        ),
        "up": ("moscow_mule", UP, made(variant(c, "moscow_mule", ice="none"), "moscow_mule")),
        "no_garnish": ("moscow_mule", NO_GARNISH, made(c, "moscow_mule", garnish=False)),
        "extra": ("moscow_mule", EXTRA, made(c, "moscow_mule", extra=(garnish("lime_wedge"),))),
        "another": (
            "moscow_mule",
            LEMON,
            made(c, "moscow_mule", garnish=False, extra=(garnish("lemon_wedge"),)),
        ),
        "splash": (
            "daiquiri",
            SODA,
            made(c, "daiquiri", extra=(poured("soda_water", 20_000, "coupe"),)),
        ),
        "dash": (
            "manhattan",
            BITTERS,
            made(c, "manhattan", extra=(poured("orange_bitters", 1_500, "coupe"),)),
        ),
    }[kind]


KINDS = ["more", "less", "without", "stirred", "rocks", "up", "no_garnish", "extra", "another"]
KINDS += ["splash", "dash"]


@pytest.mark.parametrize("kind", KINDS)
def test_made_as_asked_scores_as_made_by_the_book(catalogue, kind):
    recipe_id, ask, drink = as_asked(catalogue, kind)
    book = judged(catalogue, recipe_id, made(catalogue, recipe_id))
    assert (book.craft, book.fit, book.findings) == (100, 100, ())
    result = judged(catalogue, recipe_id, drink, ask)
    assert (result.craft, result.fit, result.outcome, result.findings) == (
        100,
        100,
        Outcome.PLEASED,
        (),
    )


IGNORED = [
    ("daiquiri", MORE_LIME, "ignored_more", {"ingredient": "lime_juice"}),
    ("daiquiri", LESS_SYRUP, "ignored_less", {"ingredient": "simple_syrup"}),
    ("daiquiri", NO_SYRUP, "ignored_without", {"ingredient": "simple_syrup"}),
    ("daiquiri", STIRRED, "ignored_method", {"method": "stir", "made": "shake"}),
    ("daiquiri", ROCKS, "ignored_rocks", {}),
    ("moscow_mule", UP, "ignored_up", {}),
    ("moscow_mule", NO_GARNISH, "ignored_no_garnish", {"garnish": "lime_wedge"}),
    ("moscow_mule", EXTRA, "ignored_extra_garnish", {"garnish": "lime_wedge"}),
    ("moscow_mule", LEMON, "ignored_another", {"garnish": "lemon_wedge"}),
    ("daiquiri", SODA, "ignored_splash", {"ingredient": "soda_water"}),
    ("manhattan", BITTERS, "ignored_dash", {"ingredient": "orange_bitters"}),
]


@pytest.mark.parametrize("recipe_id, ask, kind, values", IGNORED)
def test_made_the_house_way_is_one_fit_finding_and_craft_lets_it_be(
    catalogue, recipe_id, ask, kind, values
):
    result = judged(catalogue, recipe_id, made(catalogue, recipe_id), ask)
    assert found(result) == [("fit", kind, 25)] and result.findings[0].values == values
    assert (result.craft, result.fit, result.outcome) == (100, 75, Outcome.PLEASED)
    two = judged(catalogue, "daiquiri", made(catalogue, "daiquiri"), MORE_LIME, LESS_SYRUP)
    assert (two.fit, two.outcome) == (50, Outcome.POOR_FIT)  # two ignored: a poor fit


def test_a_vague_amount_passes_in_its_range_and_a_miss_costs_from_its_edge(catalogue):
    def lime(ul):  # the house 25 ml; "more" is 37.5 to 50 ml
        return judged(
            catalogue, "daiquiri", made(catalogue, "daiquiri", {"lime_juice": ul}), MORE_LIME
        )

    for ul in (37_500, 43_750, 50_000, 35_000):  # 35: under the range, within its tolerance
        assert lime(ul).findings == ()
    over = lime(62_000)  # 12 ml past 50, 5 of them tolerated: 0.5 a % of 50 ml
    assert found(over) == [("craft", "over_asked", 7)]
    assert over.findings[0].values == {"ingredient": "lime_juice", "target": 50.0, "ml": 12.0}
    assert found(lime(200_000)) == [("craft", "over_asked", 30)]  # overdone: at most 30
    house = made(catalogue, "daiquiri", {"lime_juice": 200_000})  # no request: at most 15
    assert found(judged(catalogue, "daiquiri", house)) == [("craft", "over", 15)]

    def syrup(ul):  # the house 15 ml; "less" is 7.5 to 11.25 ml
        drink = made(catalogue, "daiquiri", {"simple_syrup": ul})
        return judged(catalogue, "daiquiri", drink, LESS_SYRUP)

    assert syrup(7_500).findings == syrup(11_250).findings == ()
    assert found(syrup(3_000)) == [("craft", "under_asked", 17)]  # past the house's 15 most
    left = judged(
        catalogue, "daiquiri", made(catalogue, "daiquiri", {"simple_syrup": 6_000}), NO_SYRUP
    )
    assert found(left) == [("craft", "left_out", 6)]  # 1 a ml of what was to be left out


def test_made_some_third_way_is_crafts_usual_finding(catalogue):
    blended = variant(catalogue, "daiquiri", method="blend", steps=BLEND_STEPS, ice="blended")
    result = judged(catalogue, "daiquiri", made(blended, "daiquiri"), STIRRED)
    assert ("craft", "blended_instead", 10) in found(result)
    assert not [f for f in result.findings if f.part == "fit"]  # judged once
    bare = judged(catalogue, "moscow_mule", made(catalogue, "moscow_mule", garnish=False), EXTRA)
    assert found(bare) == [("craft", "missing_garnish", 5)]
    other = made(catalogue, "moscow_mule", garnish=False, extra=(garnish("olive"),))
    assert found(judged(catalogue, "moscow_mule", other, NO_GARNISH)) == [
        ("craft", "wrong_garnish", 3)
    ]
    soda = made(catalogue, "daiquiri", extra=(poured("soda_water", 60_000, "coupe"),))
    assert found(judged(catalogue, "daiquiri", soda, SODA)) == [("craft", "over_asked", 30)]
    three = made(catalogue, "moscow_mule", extra=(garnish("lime_wedge"), garnish("lime_wedge")))
    assert judged(catalogue, "moscow_mule", three).findings == ()  # up to 3 pieces, unasked
    other_drink = judged(catalogue, "daiquiri", made(catalogue, "daiquiri"), MORE_LIME)
    order = asking("gimlet", MORE_LIME)  # asked of another drink: only the named one takes it
    served = evaluate(catalogue, catalogue.recipes["daiquiri"], made(catalogue, "daiquiri"), order)
    assert found(served) == [("fit", "wrong_recipe", 60)] and other_drink.fit == 75


def test_requests_that_do_not_fit_the_recipe_are_refused(catalogue):
    def why(recipe_id, *asks):
        return problems(catalogue, catalogue.recipes[recipe_id], [Adjustment(**a) for a in asks])

    assert why("daiquiri", MORE_LIME, LESS_SYRUP, STIRRED) == []
    assert why("daiquiri", {"way": "more", "ingredient_id": "gin"}) == [
        "amount more: 'gin' is not in 'daiquiri'"
    ]
    assert why("daiquiri", {"way": "more", "ingredient_id": "unicorn"}) == [
        "amount more: unknown ingredient 'unicorn'"
    ]
    assert why("daiquiri", {**SODA, "ingredient_id": "lime_juice"}) == [
        "addition splash: 'lime_juice' is in 'daiquiri' already"
    ]
    assert why("daiquiri", {**SODA, "ingredient_id": "gin"}) == [
        "addition splash: 'gin' (spirit) does not come as a splash"
    ]
    assert why("daiquiri", {**SODA, "ingredient_id": "orange_bitters"}) == [
        "addition splash: 'orange_bitters' (bitters) does not come as a splash"
    ]
    assert why("daiquiri", {"kind": "method", "way": "shake"}) == [
        "method shake: 'daiquiri' is made so already"
    ]
    assert why("daiquiri", UP) == ["ice up: 'daiquiri' is served so already, or blended"]
    assert why("moscow_mule", ROCKS) == [
        "ice rocks: 'moscow_mule' is served so already, or blended"
    ]
    assert why("daiquiri", NO_GARNISH) == ["garnish without: 'daiquiri' has no garnish"]
    assert why("moscow_mule", {**LEMON, "ingredient_id": "lime_juice"}) == [
        "garnish another: 'lime_juice' is not a garnish"
    ]
    assert why("moscow_mule", {**LEMON, "ingredient_id": "lime_wedge"}) == [
        "garnish another: 'lime_wedge' is its garnish already"
    ]
    assert why("daiquiri", MORE_LIME, LESS_SYRUP, STIRRED, ROCKS) == ["more than 3 requests"]
    assert why("daiquiri", MORE_LIME, {**MORE_LIME, "way": "less"}) == [
        "asks for the same change twice"
    ]


def test_only_a_named_order_takes_requests_each_kind_in_its_own_shape():
    with pytest.raises(ValidationError, match="only a named order has adjustments"):
        Order(
            order_id="o", encounter_id="e", kind="recommendation", adjustments=(Adjustment(**SODA),)
        )
    with pytest.raises(ValidationError, match="asks for the same change twice"):
        asking("daiquiri", STIRRED, {"kind": "method", "way": "build"})
    with pytest.raises(ValidationError, match="more than 3 requests"):
        asking("daiquiri", MORE_LIME, LESS_SYRUP, STIRRED, ROCKS)
    for bad, why in (
        ({"kind": "method", "way": "more"}, "a method request is shake or stir"),
        ({"kind": "method", "way": "stir", "ingredient_id": "gin"}, "takes no ingredient_id"),
        ({"way": "more"}, "needs ingredient_id"),
        ({"ingredient_id": "gin"}, "a way .* or an exact volume_ul"),
        ({"kind": "ice", "way": "up", "volume_ul": 5}, "without volume_ul"),
        ({"kind": "garnish", "way": "another"}, "needs ingredient_id"),
    ):
        with pytest.raises(ValidationError, match=why):
            Adjustment(**bad)


def test_a_scripts_requests_are_checked_at_startup(tmp_path):
    shutil.copytree(ROOT / "content", tmp_path / "content")
    path = tmp_path / "content/characters/theo_park.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    first = next(v for v in data["visits"] if v["visit_id"] == "theo_park_first_visit")
    first["before_serving"][0]["asks"] = [{"way": "more", "ingredient_id": "gin"}]  # a Daiquiri
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(StartupError, match="visit 'theo_park_first_visit': amount more: 'gin'"):
        load_catalogue(tmp_path)
    first["before_serving"][0]["asks"] = [{"way": "more", "ingredient_id": "lime_juice"}]
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    assert load_catalogue(tmp_path).visits["theo_park_first_visit"].asked()[0].way == "more"
    margot = tmp_path / "content/characters/margot_hale.json"  # a recommendation: no requests
    data = json.loads(margot.read_text(encoding="utf-8"))
    data["visits"][0]["before_serving"][0]["asks"] = [MORE_LIME]
    margot.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(StartupError, match="set recipe_id"):
        load_catalogue(tmp_path)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_each_ignored_request_reads_in_both_languages(new_app, lang):
    app = new_app
    app.new_game(lang)
    texts = []
    for recipe_id, ask, _, _ in IGNORED:
        (f,) = judged(app.catalogue, recipe_id, made(app.catalogue, recipe_id), ask).findings
        texts.append(finding_text(app, f))
    assert len(set(texts)) == len(IGNORED) and not any("{" in text for text in texts)
    if lang == "en":
        assert texts[0] == "Asked for more Fresh lime juice, got the house amount"
        assert texts[3] == "Asked for it stirred, got it shaken"


# --- round 2: offline at the bar ---
S = 1_000_000_000
SUGAR = "Oh, and go easy on the sugar, please. I've been tasting caramel all night."


def theo(catalogue, level=None, recipe_id="daiquiri") -> Visit:
    """Theo's first visit: his Daiquiri (or `recipe_id`), and his second line asks for less
    syrup."""
    progress = Progress(Unlocks(catalogue), level) if level else None
    script = catalogue.visits["theo_park_first_visit"].model_copy(update={"recipe_id": recipe_id})
    return glass_on(Visit(catalogue, script, 1, "en", progress=progress))


def daiquiri(v: Visit, now: int, syrup: int = 15_000):
    """The Daiquiri, its syrup `syrup` µl: poured, shaken, strained and served."""
    for iid, ul in (("white_rum", 60_000), ("lime_juice", 25_000), ("simple_syrup", syrup)):
        now = pour(v, iid, ul, now)
    return v.serve(strain(v, shake(v, now, 3.5)))


def asks(v: Visit) -> list[tuple]:
    return [(a.kind, a.way, a.ingredient_id) for a in v.order.adjustments]


def about_it(v: Visit) -> list[tuple]:
    """The findings a syrup request bears on: fit's, and craft's about the syrup (the test
    drink's shaking and ice are judged as usual, and are not these tests')."""
    return [
        (f.part, f.kind, f.points)
        for f in v.evaluation.findings
        if f.part == "fit" or f.values.get("ingredient") == "simple_syrup"
    ]


def test_a_line_asks_as_it_is_said_and_never_changes_the_card(catalogue):
    v = theo(catalogue)
    talk(v)  # his news
    assert asks(v) == []
    assert talk(v, 2 * S) == SUGAR
    assert asks(v) == [("amount", "less", "simple_syrup")]
    assert v.targets["simple_syrup"] == 15_000  # the card's: the house amount (D054)
    daiquiri(v, 4 * S)  # the house syrup: the request ignored
    assert about_it(v) == [("fit", "ignored_less", 25)]

    asked = theo(catalogue)
    talk(asked)
    talk(asked, 2 * S)
    daiquiri(asked, 4 * S, syrup=9_000)
    assert about_it(asked) == [] and asked.evaluation.fit == 100


def test_a_request_not_said_yet_or_without_a_named_order_asks_nothing(catalogue):
    early = theo(catalogue)
    talk(early)  # served before his second line
    daiquiri(early, 2 * S)
    assert about_it(early) == []
    talk(early, 20 * S)  # after serving his lines are the after-serving ones: no request
    assert asks(early) == [] and SUGAR not in [line.text for line in early.lines]
    locked = theo(catalogue, level=1, recipe_id="negroni")  # not open: a recommendation
    talk(locked)
    assert talk(locked, 2 * S) == SUGAR and locked.order.kind == "recommendation"
    assert asks(locked) == []


def test_up_to_three_pieces_of_a_garnish_go_on_a_glass(catalogue):
    v = glass_on(Visit(catalogue, catalogue.visits["finn_dune_first_visit"], 3, "en"))
    talk(v)
    talk(v, 2 * S)  # "an extra lime wedge"
    assert asks(v) == [("garnish", "extra", None)]
    for _ in range(GARNISH_PIECES):
        v.pick_garnish("lime_wedge")
        assert v.add_garnish("glass", 3 * S)
    v.pick_garnish("lime_wedge")
    assert not v.add_garnish("glass", 3 * S) and v.garnish == "lime_wedge"  # still in hand
    assert v.drink.garnishes == ["lime_wedge"] * 3 and v.used["lime_wedge"] == 3


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_at_the_bar_the_request_is_in_the_talk_only_and_judged_on_the_results(new_app, lang):
    app = new_app
    app.new_game(lang)
    app.session.visited.add("shift1-margot_hale")  # Theo next
    app.go(Bar(app))
    app.frame([], 0)
    bar = app.scene
    v = bar.visit
    send(app, "Congratulations!")
    send(app, "What's the dish?")
    line = v.script.before_serving[1]
    assert v.lines[-1].text == getattr(line, lang) and asks(v) == [
        ("amount", "less", "simple_syrup")
    ]
    bar._pin("daiquiri")  # the player pins his Daiquiri (D057)
    card = [row for *_, row, _ in recipe_lines(app, v)]
    assert not [row for row in card if "요청" in row or "asked" in row.lower()]
    assert any(row.startswith("□ 15 ml") for row in card)  # the house amount
    daiquiri(v, app.sim.sim_ns)  # the house syrup
    ignored = finding_text(app, v.evaluation.findings[0])
    assert ignored in [row.split("	")[0] for *_, row, _ in recipe_lines(app, v)]  # once served
    v.leave()
    app.frame([], 0)
    click(app, "close")
    assert isinstance(app.scene, Results)
    click(app, "page")  # Details
    assert ignored in [row.split("	")[0] for _, _, row in app.scene.drink_rows(2000)]


# --- round 3: live and mock ---
SAVE = "a" * 32
LESS = Adjustment(way="less", ingredient_id="simple_syrup")


def test_the_offer_fits_the_drink_and_what_was_asked(catalogue):
    daiquiri = catalogue.recipes["daiquiri"]
    level1 = [r for r in catalogue.recipes if Progress(Unlocks(catalogue), 1).recipe(r)]
    offer = offered(catalogue, daiquiri, level1)
    assert LESS in offer and Adjustment(kind="ice", way="rocks") in offer
    assert Adjustment(kind="method", way="shake") not in offer  # made so already
    assert Adjustment(kind="ice", way="up") not in offer  # served so already
    assert Adjustment(kind="method", way="stir") not in offer  # no mixing glass at level 1
    assert Adjustment(kind="addition", way="splash", ingredient_id="soda_water") in offer
    assert not [a for a in offer if a.ingredient_id == "tonic_water"]  # not open at level 1
    asked = [LESS, Adjustment(kind="ice", way="rocks")]
    assert LESS not in offered(catalogue, daiquiri, level1, asked)  # asked already
    asked.append(Adjustment(kind="addition", way="splash", ingredient_id="soda_water"))
    assert offered(catalogue, daiquiri, level1, asked) == []  # 3 asked: nothing more


def theo_live(catalogue) -> Visit:
    return Visit(catalogue, catalogue.visits["theo_park_first_visit"], 1, "en")


def mock_turn(catalogue, v: Visit, said: str, now: int, can_ask: bool = True):
    """The player says `said`; the request goes through the mock backend and back. Returns
    the answer's JSON body (the reply is applied to the visit)."""
    revision = v.say(said, now, scripted=False)
    request = build_request(v, now, SAVE)
    if not can_ask:  # as the released package sends it
        request = request.model_copy(update={"can_ask": False, "asked": ()})
    answer = mock_backend(catalogue)(request.model_dump_json().encode())
    v.answer(revision, now + S, accept(answer, request, catalogue))
    return json.loads(answer[1])


def test_live_the_guests_request_reaches_a_game_that_takes_it(catalogue):
    v = theo_live(catalogue)
    first = mock_turn(catalogue, v, "Congratulations!", 0)
    assert first["reply"]["requests"] == [] and v.order.adjustments == ()
    second = mock_turn(catalogue, v, "What's the dish?", 2 * S)
    assert second["reply"]["utterance"] == SUGAR
    assert second["reply"]["requests"] == [LESS.model_dump()]
    assert v.order.adjustments == (LESS,)
    request = build_request(v, 3 * S, SAVE)
    assert request.can_ask and request.asked == (LESS,)
    assert LESS not in [o.request for o in assemble(request, catalogue).ask_options]


def test_the_released_package_never_receives_the_field(catalogue):
    v = theo_live(catalogue)
    for said, now in (("Congratulations!", 0), ("What's the dish?", 2 * S)):
        body = mock_turn(catalogue, v, said, now, can_ask=False)
        assert "requests" not in body["reply"]  # its strict parsing would refuse the field
    assert body["reply"]["utterance"] == SUGAR and v.order.adjustments == ()


def test_a_request_not_offered_is_refused_on_both_sides(catalogue):
    v = theo_live(catalogue)
    v.say("Hi", 0, scripted=False)
    request = build_request(v, 0, SAVE)
    context = assemble(request, catalogue)
    gin = Adjustment(way="more", ingredient_id="gin")  # not in a Daiquiri
    bad = DialogueReply(
        utterance="More gin!", expression_id="neutral", intent="chat", requests=(gin,)
    )
    with pytest.raises(AIError, match="is not offered"):
        parse_reply(bad.model_dump_json(), context)  # the backend's check
    response = {
        **{k: getattr(request, k) for k in ("request_id", "save_id", "branch_id", "encounter_id")},
        "base_revision": request.base_revision,
        "content_version": request.content_version,
        "prompt_version": "customer_dialogue_v4",
        "mode": "live",
        "reply": bad.model_dump(),
    }
    with pytest.raises(AIError, match="is not offered"):  # the game's, again
        accept((200, json.dumps(response).encode()), request, catalogue)
    old = assemble(request.model_copy(update={"can_ask": False}), catalogue)
    asking = bad.model_copy(update={"requests": (LESS,)})
    with pytest.raises(AIError, match="is not offered"):  # a game that does not take them
        parse_reply(asking.model_dump_json(), old)
    with pytest.raises(AIError, match="requests without a named order"):
        assemble(request.model_copy(update={"order_recipe_id": None, "asked": (LESS,)}), catalogue)
    with pytest.raises(AIError, match="'gin' is not in 'daiquiri'"):
        assemble(request.model_copy(update={"asked": (gin,)}), catalogue)


def test_the_bar_follows_a_live_request_only_when_it_can(catalogue):
    soda = Adjustment(kind="addition", way="splash", ingredient_id="soda_water")
    rocks, lime = (
        Adjustment(kind="ice", way="rocks"),
        Adjustment(way="more", ingredient_id="lime_juice"),
    )

    def asked(stock, *replies):
        v = Visit(catalogue, catalogue.visits["theo_park_first_visit"], 1, "en", stock=stock)
        for i, asks in enumerate(replies):
            revision = v.say("Hi", i * 2 * S, scripted=False)
            reply = DialogueReply(
                utterance="Hm.", expression_id="neutral", intent="chat", requests=asks
            )
            v.answer(revision, i * 2 * S + S, reply)
        return v.order.adjustments

    stocked = {item: 10**9 for item in catalogue.items}
    assert asked(stocked, (soda,)) == (soda,)
    out = {**stocked, **dict.fromkeys(catalogue.items_of["soda_water"], 0)}
    assert asked(out, (soda,)) == ()  # none left: the guest's wish cannot be followed
    assert asked(stocked, (LESS, soda), (rocks, lime)) == (LESS, soda, rocks)  # at most 3
    with pytest.raises(ValidationError):  # nor can one reply carry more
        DialogueReply(
            utterance="Hm.",
            expression_id="neutral",
            intent="chat",
            requests=(LESS, soda, rocks, lime),
        )
