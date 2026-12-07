"""T033C round 5 (D057): with live or mock dialogue a returning guest's greeting is the AI's
and chooses their order from what they remember (a drink offered, or a recommendation),
checked by the game; they come in once it is here (asked for while the bar is cleared for
them), or with the written one after 8 s. The AI says the farewell too: a reply proposing to
leave is the goodbye, and at a pause or after the last exchanges the farewell waits for the
AI's words; closing the bar keeps the written one."""

import json
import uuid

import pytest
from test_ai_lines import gimlet, line
from test_ai_live import silent, wait_for
from test_visit import MS, S

from bar_cadenza.ai.client import build_request, transport
from bar_cadenza.ai.dialogue import DialogueReply, OrderProposal
from bar_cadenza.ai.jobs import JobRunner
from bar_cadenza.ai.mock import MockGuest, mock_backend
from bar_cadenza.ai.server import assemble
from bar_cadenza.app.main import load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.encounter import InvalidTransition, Line, Outcome, Phase, VisitRecord
from bar_cadenza.domain.memory import MemoryItem
from bar_cadenza.domain.session import Session
from bar_cadenza.scenes.shell import GREETING_WAIT_NS, Bar
from bar_cadenza.systems.progression import Progress, Unlocks
from bar_cadenza.systems.visit import Visit

LAST = {"margot_hale": "gimlet", "theo_park": "daiquiri", "finn_dune": "moscow_mule"}


@pytest.fixture(scope="module")
def catalogue():
    return load_catalogue(resource_root())


def before(guest: str, outcome=Outcome.PLEASED) -> VisitRecord:
    """The guest's first visit, on shift 1: their drink served."""
    return VisitRecord(f"shift1-{guest}", 1, guest, LAST[guest], outcome, (Line("guest", "Hello"),))


def theo_back(catalogue, level=1, arriving=True) -> Visit:
    script = catalogue.visits["theo_park_return"]
    progress = Progress(Unlocks(catalogue), level)
    return Visit(
        catalogue, script, 2, "en", 0, [before("theo_park")], progress=progress,
        stage="acquaintance", arriving=arriving,
    )  # fmt: skip


def ordering(text: str, recipe: str | None) -> DialogueReply:
    proposal = OrderProposal(recipe_id=recipe) if recipe else None
    return DialogueReply(
        utterance=text, expression_id="pleased", intent="order" if recipe else "chat",
        order_proposal=proposal,
    )  # fmt: skip


def test_a_greeting_from_the_ai_chooses_the_order_within_what_is_offered(catalogue):
    v = theo_back(catalogue)
    assert not v.arrived and v.lines == [] and v.encounter.phase is Phase.ARRIVING
    with pytest.raises(InvalidTransition):  # nothing to make before he is in
        v.discard(0)
    v.arrive(ordering("Back again! A Gimlet tonight, I think.", "gimlet"), 2 * S)
    assert v.arrived and v.lines == [Line("guest", "Back again! A Gimlet tonight, I think.")]
    assert (v.order.kind, v.order.recipe_id) == ("named", "gimlet")
    assert v.encounter.phase is Phase.ORDERING and v.open_turn.said_ns == 2 * S
    v.arrive(ordering("Again?", "daiquiri"), 3 * S)  # once only
    assert len(v.lines) == 1 and v.order.recipe_id == "gimlet"

    surprise = theo_back(catalogue)
    surprise.arrive(ordering("Surprise me tonight.", None), 0)
    assert surprise.order.kind == "recommendation" and surprise.order.recipe_id is None
    locked = theo_back(catalogue)  # an advanced recipe, not open at level 1
    locked.arrive(ordering("A Ramos Gin Fizz, please.", "ramos_gin_fizz"), 0)
    assert locked.order.kind == "recommendation"

    written, scripted = theo_back(catalogue), theo_back(catalogue, arriving=False)
    written.arrive(None, 0)  # the AI failed: as if it had never been asked
    assert written.lines == scripted.lines and written.order == scripted.order


def test_the_greeting_request_holds_the_past_not_the_talk(catalogue):
    v = theo_back(catalogue, level=3)
    request = build_request(v, 0, uuid.uuid4().hex, cue="greeting")
    assert request.recent_turns == () and request.order_recipe_id is None
    assert request.last_recipe_id == "daiquiri" and request.asked == ()
    context = assemble(request, catalogue)
    assert context.last_drink == "Daiquiri" and context.order is None
    assert context.candidate_recipes[0].recipe_id == "daiquiri"  # his last drink first
    reply = build_request(v, 0, uuid.uuid4().hex)  # any other line: no last drink
    assert reply.last_recipe_id is None and assemble(reply, catalogue).last_drink is None


def test_the_mock_greets_as_the_script_does(catalogue):
    guest = MockGuest(catalogue)
    for outcome, written in ((Outcome.PLEASED, "pleased"), (Outcome.POOR_FIT, "otherwise")):
        v = Visit(
            catalogue, catalogue.visits["margot_hale_return"], 2, "en", 0,
            [before("margot_hale", outcome)], stage="acquaintance", arriving=True,
        )  # fmt: skip
        eid = "shift1-margot_hale"
        served = MemoryItem(
            f"{eid}:served", "margot_hale", eid, "event", "game",
            f"Served Gimlet: {outcome.value}", (eid,),
        )  # fmt: skip
        request = build_request(v, 0, uuid.uuid4().hex, memory=("", [served]), cue="greeting")
        said = guest.reply(assemble(request, catalogue))
        assert said.utterance == getattr(v.script.greeting, written).en
        ordered = said.order_proposal.recipe_id if said.order_proposal else None
        assert ordered == ("gimlet" if outcome is Outcome.PLEASED else "gin_fizz")  # her script's


def returns(app):
    """A second night: all three guests met on the first, their drinks pleasing them."""
    app.new_game("en")
    for guest in LAST:
        app.finish_visit(before(guest))
    app.save_game(Session("en", shift=2))
    assert app.continue_game() is None


def recording(app, greeting=None):
    """The bar's runner, posting to the mock backend; the cues asked are kept, and a
    greeting's answer is `greeting` if given (the AI's words, told apart from the script)."""
    backend, cues = mock_backend(app.catalogue), []

    def post(body: bytes):
        request = json.loads(body)
        cues.append(request["cue"])
        status, answer = backend(body)
        if greeting and request["cue"] == "greeting":
            data = json.loads(answer)
            data["reply"] = json.loads(greeting.model_dump_json())
            answer = json.dumps(data).encode()
        return status, answer

    app.runner = JobRunner(transport(post))
    return cues


def test_she_comes_in_with_the_ai_s_greeting_and_order(new_app):
    app = new_app
    returns(app)
    cues = recording(app, ordering("Evening! A Gin Rickey tonight, please.", "gin_rickey"))
    try:
        app.go(Bar(app))
        bar = app.scene
        assert bar.notice == "bar.arriving" and not bar.here  # not drawn, nothing to make yet
        wait_for(app, lambda: bar.visit.arrived)
        assert bar.here and cues == ["greeting"] and bar.notice != "bar.arriving"
        assert bar.visit.lines[0].text == "Evening! A Gin Rickey tonight, please."
        assert (bar.visit.order.kind, bar.visit.order.recipe_id) == ("named", "gin_rickey")
    finally:
        app.runner.shutdown()


def test_too_slow_a_greeting_gives_way_to_the_written_one_after_8_s(new_app):
    app = new_app
    returns(app)
    app.runner = JobRunner(silent)
    try:
        app.go(Bar(app))
        bar = app.scene
        for _ in range(GREETING_WAIT_NS // S - 1):
            app.frame([], S)
        assert not bar.visit.arrived
        app.frame([], S)
        script = bar.visit.script  # her last drink pleased her: she orders it again
        assert bar.visit.arrived and bar.visit.lines[0].text == script.greeting.pleased.en
        assert bar.visit.order.recipe_id == "gimlet"
    finally:
        app.runner.shutdown()


def test_the_next_guest_s_greeting_is_asked_for_while_the_bar_is_cleared(new_app):
    app = new_app
    returns(app)
    cues = recording(app)
    try:
        app.go(Bar(app))
        wait_for(app, lambda: app.scene.visit.arrived)
        bar = app.scene
        bar.visit.leave()  # Margot goes; nothing was made, so the bar is clear
        app.frame([], 0)
        theo = app.scene
        assert theo is not bar and theo.visit.guest.character_id == "theo_park"
        wait_for(app, lambda: theo._greeting_job is None)  # here before he is
        assert cues == ["greeting", "greeting"] and not theo.visit.arrived
        for _ in range(app.catalogue.balance.next_guest_ms // 1000):
            app.frame([], S)
        assert (
            theo.visit.arrived and theo.visit.lines[0].text == theo.visit.script.greeting.pleased.en
        )
    finally:
        app.runner.shutdown()


def test_the_ai_says_the_farewell_and_closing_the_bar_keeps_the_written_one(catalogue):
    script = catalogue.visits["margot_hale_first_visit"]

    def drinking() -> tuple[Visit, int]:
        """Margot with her drink finished, the player typing all the while (no nudge)."""
        v = Visit(catalogue, script, 1, "en")
        v.ai_lines = True
        gimlet(v)
        v.cue_said(None, v.served_ns)  # her reaction, written
        finished = v.served_ns + script.drink_ms * MS
        v.update(finished, typing=True)
        return v, finished

    pause = catalogue.balance.closing_pause_ms * MS
    v, finished = drinking()
    v.update(finished + pause)  # a pause once it is finished: her farewell is called for
    assert v.cue.kind == "farewell" and not v.gone
    v.cue_said(line("Goodnight, and thank you."), finished + pause + S)
    assert v.gone and v.lines[-1].text == "Goodnight, and thank you."
    assert script.farewell.en not in [x.text for x in v.lines]

    stays, finished = drinking()
    stays.update(finished + pause)
    stays.say("One more thing!", finished + pause + S)  # talked over: she stays to hear it
    assert stays.cue is None and not stays.gone
    stays.update(finished + pause + S + 2 * S)  # her written reply (the say was scripted)
    stays.update(finished + 2 * pause + 4 * S)  # another pause: the farewell again
    assert stays.cue.kind == "farewell"
    stays.cue_said(None, finished + 2 * pause + 5 * S)  # the AI failed: the written one
    assert stays.gone and stays.lines[-1].text == script.farewell.en

    closed, _ = drinking()
    closed.leave()  # Close the bar: the written farewell, nothing asked of the AI
    assert closed.gone and closed.lines[-1].text == script.farewell.en and closed.cue is None
