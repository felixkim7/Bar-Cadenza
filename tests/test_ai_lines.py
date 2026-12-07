"""T033C round 4 (D057): with live or mock dialogue, the guest's lines nobody asked for (a
question in a lull, the nudge, the reaction to the served drink, a remark on a drink thrown
out) are written by the AI through the dialogue contract's `cue`; the written line stands in
when the AI fails or is slow, and a reaction or discard remark the player talks over is said
first, written. An older game's request (no cue, 12 lines) is answered as before; this game
sends 20 recent lines."""

import json
import uuid

import pytest
from conftest import glass_on
from test_ai_live import open_bar, send, wait_for
from test_visit import S, make, pour

from bar_cadenza.ai.client import build_request, transport
from bar_cadenza.ai.dialogue import RECENT_TURNS, DialogueReply, DialogueRequest
from bar_cadenza.ai.jobs import JobRunner
from bar_cadenza.ai.mock import MockGuest, mock_backend
from bar_cadenza.ai.server import assemble
from bar_cadenza.app.main import load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.encounter import Line, Outcome, VisitRecord
from bar_cadenza.systems.progression import Progress, Unlocks
from bar_cadenza.systems.visit import CUE_WAIT_NS, REPLY_DELAY_NS, Visit


@pytest.fixture(scope="module")
def catalogue():
    return load_catalogue(resource_root())


def face(outcome) -> str:
    """The face of the reaction to a drink that went `outcome` (T033)."""
    return {"pleased": "pleased", "unfinished": "concerned"}.get(outcome, "disappointed")


def gimlet(v: Visit, now: int = 0):
    """Pin a Gimlet, its glass on the counter, make it and serve it; returns the outcome."""
    v.choose_recipe("gimlet")
    return make(glass_on(v), "gimlet", now)


def line(text: str, mood: str = "neutral") -> DialogueReply:
    return DialogueReply(utterance=text, expression_id=mood, intent="chat")


def margot(catalogue, lang="en") -> Visit:
    """Margot's first visit at level 3, a stranger, the AI writing her lines nobody asked for."""
    script = catalogue.visits["margot_hale_first_visit"]
    progress = Progress(Unlocks(catalogue), 3)
    v = Visit(catalogue, script, 1, lang, progress=progress, stage="stranger")
    v.ai_lines = True
    return v


def test_her_question_and_nudge_wait_for_the_ai_s_words(catalogue):
    v = margot(catalogue)
    v.update(30 * S)  # her order unanswered: a nudge is called for, not said yet
    assert v.cue.kind == "nudge" and len(v.lines) == 1 and v.face(30 * S) == "thoughtful"
    assert v.cue_said(line("Still with me?"), 32 * S) and not v.cue_said(line("Again?"), 33 * S)
    assert v.lines[-1].text == "Still with me?" and v.cue is None
    v.say("Sorry, long night.", 33 * S)
    t = 33 * S + REPLY_DELAY_NS
    v.update(t)  # her written reply (the say was scripted)
    v.update(t + 15 * S)
    assert v.cue.kind == "question" and v.open_turn is None  # her reply's wait let go
    v.cue_said(line("So how long have you tended bar?"), t + 17 * S)
    assert v.lines[-1].text == "So how long have you tended bar?"
    assert v.open_turn.said_ns == t + 17 * S  # its own wait, from when it is said
    v.say("Two years.", t + 20 * S)  # answered: none is called for any more
    assert v.cue is None


def test_the_reaction_keeps_the_outcome_s_face_and_written_lines_stand_in(catalogue):
    v = margot(catalogue)
    now = pour(v, "gin", 30_000)
    assert v.discard(now) and v.cue.kind == "discarded" and v.lines[-1].speaker == "guest"
    v.update(now + CUE_WAIT_NS - 1)
    assert v.cue is not None
    v.update(now + CUE_WAIT_NS)  # the AI too slow: the written remark
    assert v.cue is None and v.lines[-1].text == v.script.discarded.en
    outcome = gimlet(v, now + CUE_WAIT_NS)
    assert v.cue.kind == "reaction" and v.cue.mood == face(outcome)
    v.cue_said(line("Oh, that is lovely.", "thoughtful"), v.served_ns + 2 * S)
    assert v.lines[-1].text == "Oh, that is lovely." and v.expression == face(outcome)

    talked_over = margot(catalogue)
    gimlet(talked_over)
    talked_over.say("Enjoy!", talked_over.served_ns + S)  # before her reaction came
    reaction = getattr(talked_over.script.reactions, talked_over.outcome.value).en
    assert [x.text for x in talked_over.lines[-2:]] == [reaction, "Enjoy!"]

    offline = margot(catalogue)
    offline.update(30 * S)
    offline.ai_lines = False  # live dialogue turned off meanwhile: the written nudge
    offline.update(30 * S + 1)
    assert offline.lines[-1].text == offline.script.nudge.en and offline.cue is None


def test_the_contract_carries_the_cue_and_an_older_game_s_request_is_answered(catalogue):
    theo = Visit(catalogue, catalogue.visits["theo_park_first_visit"], 1, "en", stage="stranger")
    for n in range(RECENT_TURNS):
        theo.say(f"Line {n}.", n * S)
        theo.answer(theo.encounter.revision, n * S)
    request = build_request(theo, 30 * S, uuid.uuid4().hex, cue="question")
    assert request.cue == "question" and len(request.recent_turns) == RECENT_TURNS == 20
    context = assemble(request, catalogue)
    assert context.cue == "question" and context.ask_options == ()  # no request in a question
    assert assemble(request.model_copy(update={"cue": "reply"}), catalogue).ask_options

    older = json.loads(build_request(theo, 30 * S, uuid.uuid4().hex).model_dump_json())
    for name in ("cue", "can_ask", "asked"):  # what the released package never sends
        del older[name]
    older["recent_turns"] = older["recent_turns"][-12:]
    assert DialogueRequest.model_validate_json(json.dumps(older), strict=True).cue == "reply"
    status, body = mock_backend(catalogue)(json.dumps(older).encode())
    assert status == 200 and "requests" not in json.loads(body)["reply"]


def test_her_questions_from_earlier_visits_go_with_every_request(catalogue):
    """The user's request 2026-12-07: a guest never asks the same question twice. The
    questions they asked before go to the AI (`asked_before`), and the mock skips them too."""
    before = ("Do you have a favourite way to unwind?", "How long have you worked here?")
    lines = (Line("guest", before[0]), Line("guest", "Lovely."), Line("guest", before[1]))
    earlier = [VisitRecord("shift1-margot_hale", 1, "margot_hale", None, Outcome.PLEASED, lines)]
    v = Visit(
        catalogue, catalogue.visits["margot_hale_casual"], 2, "en", 0, earlier, stage="stranger"
    )
    assert v.asked_before == before  # her questions, not her other lines
    request = build_request(v, 0, uuid.uuid4().hex, cue="question")
    context = assemble(request, catalogue)
    assert request.asked_before == context.asked_before == before
    first = v.guest.questions["stranger"][0].en
    v.asked_before = (first,)
    request = build_request(v, 0, uuid.uuid4().hex, cue="question")
    assert MockGuest(catalogue).reply(assemble(request, catalogue)).utterance != first


def test_the_mock_answers_each_cue_with_the_written_line(catalogue):
    guest = MockGuest(catalogue)
    v = margot(catalogue, "ko")

    def said(cue):
        request = build_request(v, v.served_ns or 0, uuid.uuid4().hex, cue=cue)
        return guest.reply(assemble(request, catalogue)).utterance

    questions = [q.ko for q in v.guest.questions["stranger"]]
    assert said("question") == questions[0] and said("nudge") == v.script.nudge.ko
    v.lines.append(Line("guest", questions[0]))  # heard: the next one
    assert said("question") == questions[1] and said("discarded") == v.script.discarded.ko
    v.ai_lines = False
    outcome = gimlet(v)
    assert said("reaction") == getattr(v.script.reactions, outcome.value).ko


def test_the_bar_asks_the_ai_for_her_reaction_and_question(new_app):
    app = new_app
    backend, cues = mock_backend(app.catalogue), []

    def post(body: bytes):
        request = json.loads(body)
        cues.append(request["cue"])
        status, answer = backend(body)
        if request["cue"] != "reply":  # the AI's words, told apart from the written line
            data = json.loads(answer)
            data["reply"]["utterance"] = f"(AI) {request['cue']}"
            answer = json.dumps(data).encode()
        return status, answer

    app.runner = JobRunner(transport(post))
    try:
        bar = open_bar(app, "en")
        v = bar.visit
        gimlet(v, app.sim.sim_ns)
        wait_for(app, lambda: v.lines[-1].text == "(AI) reaction")
        assert cues == ["reaction"] and v.expression == face(v.outcome)
        send(app, "Glad you like it.")
        wait_for(app, lambda: v.lines[-1].speaker == "guest")  # her reply, through the AI
        for _ in range(15):  # then 15 s of quiet (a frame is at most 1 s)
            app.frame([], S)
        wait_for(app, lambda: v.lines[-1].text == "(AI) question")
        assert cues == ["reaction", "reply", "question"]
    finally:
        app.runner.shutdown()
