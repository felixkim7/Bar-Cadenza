"""T029: how the player talked with the guest, judged apart from the dialogue. A judgement must
rest on the player's own lines, in the save's language, and has no field for a score or money;
the game scores it, leaving out what has no evidence; without one there is no score and the
neutral tip. How well the live model judges is the backend's paid check, on the same
conversations (rapport_cases.json)."""

import json
import uuid

import pytest
from rapport_cases import CASES, rapport_request
from test_visit import S, new_visit, pour
from test_visit_pacing import serve

from bar_cadenza.ai.client import accept_rapport
from bar_cadenza.ai.dialogue import AIError, ErrorCode
from bar_cadenza.ai.rapport import (
    RAPPORT,
    RapportReply,
    assemble_rapport,
    check_rapport,
    handle_rapport,
    mock_rapports,
    render_rapport,
)
from bar_cadenza.app.main import load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.catalogue import ContentError, build_catalogue
from bar_cadenza.domain.encounter import Line, Outcome, VisitRecord
from bar_cadenza.persistence.saves import CONTENT_VERSION
from bar_cadenza.systems.rapport import assess, not_judged, unjudgeable


@pytest.fixture(scope="module")
def catalogue():
    return load_catalogue(resource_root())


def judged(level, line="shift3-margot_hale#1", note="You asked about the dress."):
    return {"evidence": [line], "note": note, "level": level}


def reply(**levels):
    """A judgement of these dimensions (a level, or the whole dict), the others null."""
    names = ("attention", "relevance", "boundaries", "continuity", "respect")
    given = {n: judged(v) if isinstance(v, int) else v for n, v in levels.items()}
    return {name: given.get(name) for name in names}


def parsed(**levels) -> RapportReply:
    return RapportReply.model_validate_json(json.dumps(reply(**levels)), strict=True)


def answer(request, catalogue, raw):
    """The backend's answer when the model says `raw`."""
    body = request.model_dump_json().encode()
    return handle_rapport(body, catalogue, CONTENT_VERSION, lambda r, c: raw, "live")


# --- the request ---
@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("case", CASES.values(), ids=CASES)
def test_each_calibration_conversation_goes_through_the_contract(catalogue, case, lang):
    request = rapport_request(case, lang, catalogue)
    result = accept_rapport(mock_rapports(catalogue)(request.model_dump_json().encode()), request)
    assert set(result.attention.evidence) <= {
        line.line_id for line in request.lines if line.speaker == "bartender"
    }
    rapport = assess(result, catalogue.balance)
    assert rapport.score == 50 and rapport.band == "neutral"  # the mock cannot judge


def test_the_calibration_set_covers_what_the_task_asks_for():
    assert {"venting_heard", "advice_welcome", "respectful_disagreement", "busy_short"} < set(CASES)
    assert {"ignored_preference", "manipulation", "short_attentive", "long_generic"} < set(CASES)


def test_the_model_gets_the_talk_as_data_and_no_time_score_or_money(catalogue):
    request = rapport_request(CASES["manipulation"], "en", catalogue)
    instructions, data = render_rapport(assemble_rapport(request, catalogue))
    said = CASES["manipulation"]["lines"][1][1]
    assert said not in instructions and said in json.loads(data)["lines"][1]["text"]
    assert set(json.loads(data)) == {
        "language", "guest_name", "told_facts", "previous_summary", "notes", "lines"
    }  # fmt: skip
    assert set(json.loads(data)["lines"][0]) == {"line_id", "speaker", "text", "busy"}


def test_lines_said_while_making_the_drink_are_marked(catalogue):
    v = new_visit(catalogue)
    v.say("Long day?", 0)  # nothing begun
    v.update(5 * S)
    now = pour(v, "gin", 22_500, 5 * S)
    v.say("One sec.", now)  # a drink begun, though no pour is held just now
    v.update(now + 5 * S)
    assert v.discard(now + 5 * S)
    now = serve(v, now + 5 * S)
    v.say("There. Tell me more.", now)  # served
    said = [i for i, line in enumerate(v.lines) if line.speaker == "you"]
    assert v.busy_lines == [said[1]]
    request = rapport_request(CASES["busy_short"], "ko", catalogue)
    assert [line.busy for line in request.lines] == [False, True, False, True, False, False, False]


# --- what may come back ---
@pytest.mark.parametrize(
    "bad",
    [
        {"attention": judged(3, "shift3-margot_hale#0")},  # the guest's line
        {"attention": judged(3, "shift3-margot_hale#99")},  # no such line
        {"attention": judged(3, "shift1-margot_hale#1")},  # another visit's
        {"attention": judged(3) | {"evidence": []}},  # none
        {"attention": judged(5)},
        {"attention": judged(-1)},
        {"attention": judged(3, note="드레스에 대해 물어봤어요.")},  # not the save's language
        {"attention": judged(3, note=" ")},
        {"attention": judged(3, note="x" * 121)},
        {"attention": judged(3) | {"tip": 1000}},
        {"tip": 1000},
        {"score": 100},
    ],
)
def test_an_unusable_judgement_is_refused(catalogue, bad):
    request = rapport_request(CASES["venting_heard"], "en", catalogue)
    status, body = answer(request, catalogue, json.dumps(reply(respect=3) | bad))
    assert status == 502 and json.loads(body)["error"] == "INVALID_RESPONSE"
    with pytest.raises(AIError) as error:
        accept_rapport((status, body), request)
    assert error.value.code is ErrorCode.INVALID_RESPONSE


def test_the_game_checks_the_answer_again_and_that_it_answers_this_visit(catalogue):
    request = rapport_request(CASES["venting_heard"], "en", catalogue)
    status, body = answer(request, catalogue, json.dumps(reply(attention=3, respect=3)))
    assert status == 200
    assert accept_rapport((status, body), request).attention.level == 3
    for change in ({"encounter_id": "shift9-margot_hale"}, {"request_id": uuid.uuid4().hex}):
        with pytest.raises(AIError):
            accept_rapport((200, json.dumps(json.loads(body) | change).encode()), request)
    guests = parsed(attention=judged(3, "shift3-margot_hale#0"))
    with pytest.raises(AIError):
        check_rapport(guests, request)


def test_a_failing_model_a_stale_game_and_an_unjudgeable_visit_are_codes(catalogue):
    request = rapport_request(CASES["venting_heard"], "en", catalogue)
    body = request.model_dump_json().encode()

    def down(r, c):
        raise RuntimeError("secret")

    status, answered = handle_rapport(body, catalogue, CONTENT_VERSION, down, "live")
    assert status == 503 and b"secret" not in answered
    assert handle_rapport(body, catalogue, CONTENT_VERSION + 1, down, "live")[0] == 409
    guest_only = tuple(line for line in request.lines if line.speaker == "guest")
    silent = request.model_copy(update={"lines": guest_only})
    assert answer(silent, catalogue, json.dumps(reply()))[0] == 400
    assert RAPPORT.prompt_version == "rapport_evaluation_v1"


# --- the score ---
def test_the_score_is_the_weighted_mean_of_what_was_judged(catalogue):
    b = catalogue.balance
    weights = [getattr(b, f"rapport_{n}") for n in RapportReply.model_fields]
    assert sum(weights) == 100
    every = dict.fromkeys(RapportReply.model_fields, 4)
    assert assess(parsed(**every), b).score == 100
    assert assess(parsed(**dict.fromkeys(every, 0)), b).score == 0
    assert assess(parsed(**(every | {"attention": 0})), b).score == 75  # its weight is 25
    # no evidence of continuity: left out, not a zero
    assert assess(parsed(attention=4, relevance=4, boundaries=4, respect=4), b).score == 100
    # 25 x 4 and 20 x 1 of 45: 67
    assert assess(parsed(attention=4, respect=1), b).score == 67


def test_bands_and_too_little_to_judge(catalogue):
    b = catalogue.balance
    for level, band in ((0, "low"), (1, "low"), (2, "neutral"), (3, "high"), (4, "high")):
        assert assess(parsed(attention=level, respect=level), b).band == band
    for few in (parsed(), parsed(attention=4)):
        rapport = assess(few, b)
        assert (rapport.score, rapport.band, rapport.why) == (None, "neutral", "insufficient")
    failed = not_judged("PROVIDER_UNAVAILABLE")
    assert (failed.score, failed.band) == (None, "neutral")  # never a fake zero


def test_the_scripts_and_a_silent_player_are_not_judged():
    def visit(mode, *lines):
        return VisitRecord("shift1-margot_hale", 1, "margot_hale", None, Outcome.NOT_SERVED,
                           lines, mode=mode)  # fmt: skip

    hello, hi = Line("guest", "Evening."), Line("you", "Hi.")
    assert unjudgeable(visit("offline", hello, hi)) == "offline"
    assert unjudgeable(visit("live", hello)) == "silent"
    assert unjudgeable(visit("live", hello, hi)) is None


def test_bands_the_wrong_way_round_are_refused():
    name = "content/catalog/balance.json"
    content = json.loads((resource_root() / name).read_text(encoding="utf-8"))
    content["balance"] |= {"rapport_low": 80}
    with pytest.raises(ContentError, match="rapport_low"):
        build_catalogue({name: json.dumps(content)})
