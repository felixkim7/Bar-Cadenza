"""T028: returning guests. A guest met before plays their next script, greets by how the last
visit went and orders a pleasing drink again; what they told counts as told; their memory
goes with live requests; a later visit's secret never comes up early; and after a reload a
return, even one whose AI reply fails, keeps to the saved story."""

import json

import pytest
from test_ai_live import choose, failing, send, wait_for

from bar_cadenza.ai.client import build_request
from bar_cadenza.ai.dialogue import AIError
from bar_cadenza.ai.jobs import JobRunner
from bar_cadenza.ai.mock import mock_backend
from bar_cadenza.ai.server import assemble, eligible_facts
from bar_cadenza.app.main import load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.encounter import Line, Outcome, VisitRecord
from bar_cadenza.domain.memory import MemoryItem
from bar_cadenza.domain.session import Session
from bar_cadenza.scenes.shell import Bar
from bar_cadenza.systems.visit import Visit, script_for_shift

CATALOGUE = load_catalogue(resource_root())
SAVE_ID = "a" * 32


def first(outcome=Outcome.PLEASED, recipe="bees_knees", facts=("margot_team_lead",)):
    return VisitRecord(
        "shift1-margot_hale", 1, "margot_hale", recipe, outcome,
        (Line("guest", "Hello"),), facts,
    )  # fmt: skip


def test_guests_take_turns_and_a_returning_one_plays_the_next_script():
    theo = VisitRecord("shift1-theo_park", 1, "theo_park", "daiquiri", Outcome.PLEASED)
    met = [first(), theo]

    def night(shift, visits):  # all three a night, in the balance's guest_order (T033)
        return [script_for_shift(CATALOGUE, shift, visits, seat=i).visit_id for i in range(3)]

    firsts = ["margot_hale_first_visit", "theo_park_first_visit", "finn_dune_first_visit"]
    assert night(1, met) == firsts  # the same scripts again for night 1 itself
    assert night(2, met) == ["margot_hale_return", "theo_park_return", "finn_dune_first_visit"]
    again = [*met, VisitRecord("shift2-margot_hale", 2, "margot_hale", None, Outcome.NOT_SERVED)]
    assert script_for_shift(CATALOGUE, 3, again).visit_id == "margot_hale_return"  # the last


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_return_greets_by_the_last_visit_and_orders_a_pleasing_drink_again(lang):
    script = CATALOGUE.visits["margot_hale_return"]
    pleased = Visit(CATALOGUE, script, 3, lang, earlier=[first()])
    assert pleased.lines[0].text == getattr(script.greeting.pleased, lang)
    assert (pleased.order.kind, pleased.order.recipe_id) == ("named", "bees_knees")
    let_down = Visit(CATALOGUE, script, 3, lang, earlier=[first(Outcome.POOR_FIT)])
    assert let_down.lines[0].text == getattr(script.greeting.otherwise, lang)
    assert (let_down.order.kind, let_down.order.recipe_id) == ("named", "gin_fizz")  # (T033C)


def test_what_was_told_before_is_known_and_the_memory_goes_with_the_request():
    visit = Visit(CATALOGUE, CATALOGUE.visits["margot_hale_return"], 3, "en", earlier=[first()])
    items = [
        MemoryItem("e:fact:x", "margot_hale", "e", "fact", "guest", "a fact", ("e#0",)),
        MemoryItem("e:ai:0", "margot_hale", "e", "promise", "bartender", "Old", ("e#1",)),
        MemoryItem("e:ai:1", "margot_hale", "e", "said", "guest", "Sews", ("e#2",), "inference"),
        MemoryItem("e:ai:2", "margot_hale", "e", "promise", "bartender", "New", ("e#1",)),
    ]
    items[1] = MemoryItem(**{**items[1].__dict__, "status": "superseded"})
    request = build_request(visit, 0, SAVE_ID, memory=("Margot likes gin.", items))
    assert request.told_facts == ("margot_team_lead",) and request.visit_id == "margot_hale_return"
    assert request.memory_summary == "Margot likes gin."
    assert [(m.text, m.confirmed) for m in request.memories] == [("Sews", False), ("New", True)]
    context = assemble(request, CATALOGUE)
    assert context.visit_number == 2 and context.memories == request.memories
    assert {f.fact_id: f.told for f in context.facts}["margot_team_lead"] is True


def test_the_ai_is_told_the_real_count_of_visits():
    """The user's request 2026-12-06: a third visit replaying the return is visit 3, not the
    script's 2; a request from before says the script's number; a count lower than the
    script's is refused."""
    third = [first(), VisitRecord("shift3-margot_hale", 3, "margot_hale", None, Outcome.POOR_FIT)]
    visit = Visit(CATALOGUE, CATALOGUE.visits["margot_hale_return"], 5, "en", earlier=third)
    request = build_request(visit, 0, SAVE_ID)
    assert request.visit_number == 3 and assemble(request, CATALOGUE).visit_number == 3
    older = request.model_copy(update={"visit_number": None})
    assert assemble(older, CATALOGUE).visit_number == 2
    with pytest.raises(AIError, match="not for a visit 1"):
        assemble(request.model_copy(update={"visit_number": 1}), CATALOGUE)


def test_a_later_visits_secret_never_comes_up_early():
    def ids(**kw):
        return {f.fact_id for f in eligible_facts(CATALOGUE, "margot_hale", **kw)}

    assert "margot_deposit" not in ids(served=True)  # the first visit's
    story = ids(served=False, visit_id="margot_hale_return")
    assert {"margot_deposit", "margot_studio"} <= story  # the first's too
    casual = ids(served=True, visit_id="margot_hale_casual")  # a casual return (T032)
    assert "margot_studio" in casual and "margot_deposit" not in casual
    assert "theo_business_school" not in {
        f.fact_id for f in eligible_facts(CATALOGUE, "theo_park", True)
    }
    visit = Visit(CATALOGUE, CATALOGUE.visits["theo_park_return"], 4, "en")
    request = build_request(visit, 0, SAVE_ID).model_copy(update={"character_id": "margot_hale"})
    with pytest.raises(AIError):  # a script that is not the guest's
        assemble(request, CATALOGUE)


def test_the_mock_speaks_the_return_scripts_lines():
    script = CATALOGUE.visits["theo_park_return"]
    met = [VisitRecord("shift2-theo_park", 2, "theo_park", "daiquiri", Outcome.PLEASED)]
    visit = Visit(CATALOGUE, script, 4, "ko", earlier=met)
    visit.say("리뷰는 어땠어요?", 0, scripted=False)
    request = build_request(visit, 0, SAVE_ID)
    status, body = mock_backend(CATALOGUE)(request.model_dump_json().encode())
    assert status == 200 and json.loads(body)["reply"]["utterance"] == script.before_serving[0].ko


def test_after_a_reload_a_return_whose_reply_fails_keeps_to_the_saved_story(new_app):
    app = new_app
    app.new_game("en")
    app.finish_visit(first())
    app.save_game(Session("en", shift=4))  # Margot's turn again
    assert app.continue_game() is None  # as after a restart: all from the save
    app.runner = JobRunner(failing)
    try:
        app.go(Bar(app))
        bar = app.scene
        wait_for(app, lambda: bar.visit.arrived)  # her greeting failed: the written one (T033C)
        script = CATALOGUE.visits["margot_hale_return"]
        assert bar.visit.script == script and bar.visit.lines[0].text == script.greeting.pleased.en
        assert (
            bar.visit.known == ("margot_team_lead",) and bar.visit.order.recipe_id == "bees_knees"
        )
        send(app, "How was your week?")
        wait_for(app, lambda: bar.failed is not None)
        choose(app, "script")
        assert bar.visit.lines[-1].text == script.before_serving[0].en
        assert bar.visit.guest == CATALOGUE.characters["margot_hale"]  # identity is content
    finally:
        app.runner.shutdown()
