"""T033C round 1 (D056, D057): the recipe card is filled only by the player's pin. It starts
empty for every order; a recipe can be pinned or changed at any time before serving; serving
needs one; the drink is judged as the pinned recipe, the guest's requests on top (D054);
nothing pins on its own: no default, no named order, no AI proposal."""

import pytest
from conftest import glass_on, strain
from test_requests import daiquiri
from test_visit import pour, shake, talk

from bar_cadenza.ai.dialogue import DialogueReply, OrderProposal
from bar_cadenza.app.main import load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.encounter import InvalidTransition
from bar_cadenza.scenes.shell import Bar, recipe_lines
from bar_cadenza.systems.visit import Visit

S = 1_000_000_000


@pytest.fixture(scope="module")
def catalogue():
    return load_catalogue(resource_root())


def first_visit(catalogue, guest: str) -> Visit:
    return Visit(catalogue, catalogue.visits[f"{guest}_first_visit"], 1, "en")


def test_the_card_starts_empty_and_only_the_player_pins(catalogue):
    theo, margot = first_visit(catalogue, "theo_park"), first_visit(catalogue, "margot_hale")
    assert theo.order.recipe_id == "daiquiri" and theo.recipe_id is None  # named: not on it
    assert margot.order.kind == "recommendation" and margot.recipe_id is None  # no default
    assert theo.targets == {} and theo.recipe is None
    proposal = DialogueReply(
        utterance="A Gin Rickey sounds perfect.",
        expression_id="pleased",
        intent="order",
        order_proposal=OrderProposal(recipe_id="gin_rickey"),
    )
    margot.answer(margot.say("A Gin Rickey?", 0, scripted=False), S, proposal)
    assert margot.recipe_id is None and margot.order.kind == "recommendation"  # not pinned


def test_a_pin_can_change_until_the_drink_is_served_which_needs_one(catalogue):
    v = first_visit(catalogue, "theo_park")
    now = pour(v, "white_rum", 60_000)  # the drink started with nothing pinned
    v.choose_recipe("gimlet")
    v.choose_recipe("daiquiri")  # changed mid-drink
    assert v.recipe_id == "daiquiri" and v.targets["simple_syrup"] == 15_000  # the house's
    unpinned = first_visit(catalogue, "theo_park")
    unpinned.choose_glass("coupe")
    pour(unpinned, "white_rum", 30_000)
    with pytest.raises(InvalidTransition, match="no recipe pinned"):
        unpinned.serve(now)
    served = glass_on(first_visit(catalogue, "theo_park"))  # pins his Daiquiri, as a player
    daiquiri(served, 0)
    with pytest.raises(InvalidTransition, match="served"):
        served.choose_recipe("gimlet")


def test_the_drink_is_judged_as_pinned_with_the_guests_requests_on_top(catalogue):
    asked = glass_on(first_visit(catalogue, "theo_park"))
    talk(asked)
    talk(asked, 2 * S)  # "go easy on the sugar"
    daiquiri(asked, 4 * S, syrup=9_000)  # less, as asked, though the card says 15 ml
    assert asked.targets["simple_syrup"] == 15_000
    assert not [f for f in asked.evaluation.findings if f.part == "fit"]
    other = first_visit(catalogue, "theo_park")
    other.choose_recipe("gimlet")  # he ordered a Daiquiri
    glass_on(other)
    for iid, ul in (("gin", 60_000), ("lime_juice", 30_000), ("simple_syrup", 30_000)):
        pour(other, iid, ul)
    other.serve(strain(other, shake(other, 0, 3.5)))
    assert ("fit", "wrong_recipe", 60) in [
        (f.part, f.kind, f.points) for f in other.evaluation.findings
    ]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_at_the_bar_the_card_asks_for_a_pin_and_serve_waits_for_one(new_app, lang):
    app = new_app
    app.new_game(lang)
    app.go(Bar(app))
    app.frame([], 0)
    bar, t = app.scene, app.t
    rows = [row for *_, row, _ in recipe_lines(app, bar.visit)]
    assert rows == [t("bar.recipe_card"), t("bar.no_pin")]
    bar.visit.choose_glass("coupe")
    pour(bar.visit, "gin", 30_000, app.sim.sim_ns)
    bar._button("serve")
    assert bar.notice == "bar.pin_first" and not bar.visit.served
    assert bar.why_not("gimlet") is None  # pinning is open though the drink is started
    bar._pin("gimlet")
    rows = [row for *_, row, _ in recipe_lines(app, bar.visit)]
    assert rows[1] == getattr(app.catalogue.recipes["gimlet"].name, lang)
