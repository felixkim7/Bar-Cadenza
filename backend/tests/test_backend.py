"""The Render backend (T025): routes, auth, the allowance, the knowledge artifact, vector
retrieval and the OpenAI adapter, with a deterministic fake embedder and a fake OpenAI client:
no network, no key, no paid call. The paid checks at the end run only when asked
(BAR_CADENZA_LIVE_TESTS=1 with OPENAI_API_KEY set)."""

import asyncio
import dataclasses
import hashlib
import json
import logging
import math
import os
import re
import uuid
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from rapport_cases import CASES, misses, rapport_request

from app import load_catalogue, provider
from app.access import DEV, Access, digest, new_code
from app.access import main as make_code
from app.knowledge import ARTIFACT, DIMENSIONS, ArtifactError, Knowledge, build, check, read
from app.main import Allowance, Ledger, create_app
from app.provider import cost, embedder, generator, metered, reply_schema, worst_case
from bar_cadenza.ai.client import (
    accept,
    accept_rapport,
    accept_summary,
    build_request,
    build_summary,
)
from bar_cadenza.ai.dialogue import DialogueReply, DrinkSnapshot, ErrorCode, GuestFact
from bar_cadenza.ai.server import PROMPT_VERSION, assemble, eligible_facts, render
from bar_cadenza.domain.catalogue import Fact, Localized
from bar_cadenza.domain.encounter import Line, Outcome, VisitRecord
from bar_cadenza.domain.memory import MemoryItem
from bar_cadenza.systems.rapport import assess
from bar_cadenza.systems.recipe_book import fold
from bar_cadenza.systems.visit import Visit, script_for_shift

MODEL = "text-embedding-3-small"
TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture(scope="module")
def catalogue():
    return load_catalogue()


def fake_vector(text: str) -> list[float]:
    """Letter trigrams hashed into DIMENSIONS, unit length: texts sharing words are near."""
    folded = fold(text)
    vector = [0.0] * DIMENSIONS
    for i in range(len(folded) - 2):
        vector[int(hashlib.md5(folded[i : i + 3].encode()).hexdigest(), 16) % DIMENSIONS] += 1
    norm = math.sqrt(sum(x * x for x in vector)) or 1.0
    return [x / norm for x in vector]


class Counted:
    def __init__(self):
        self.texts: list[str] = []

    def __call__(self, texts: list[str]) -> list[list[float]]:
        self.texts += texts
        return [fake_vector(t) for t in texts]


class FakeOpenAI:
    """The two calls the backend makes, recorded; `reply(kwargs)` gives the model's text."""

    def __init__(self, reply=None, status="completed", refuse=False):
        self.calls: list[dict] = []
        self.embedded: list[str] = []
        self.reply = reply or self.say_hello
        self.status, self.refuse = status, refuse
        self.responses = SimpleNamespace(create=self._respond)
        self.embeddings = SimpleNamespace(create=self._embed)

    @staticmethod
    def say_hello(kwargs) -> str:
        korean = json.loads(kwargs["input"])["language"] == "ko"
        return json.dumps(
            {
                "utterance": "안녕하세요." if korean else "Hello there.",
                "expression_id": "neutral",
                "intent": "chat",
                "order_proposal": None,
                "new_revelations": [],
            }
        )

    def _respond(self, **kwargs):
        self.calls.append(kwargs)
        kind = "refusal" if self.refuse else "output_text"
        return SimpleNamespace(
            status=self.status,
            output=[SimpleNamespace(content=[SimpleNamespace(type=kind)])],
            output_text=self.reply(kwargs),
            usage=SimpleNamespace(input_tokens=10_000, output_tokens=1_000),  # $0.015
        )

    def _embed(self, model, input, dimensions):
        assert model == MODEL and dimensions == DIMENSIONS
        self.embedded += input
        data = [SimpleNamespace(index=i, embedding=fake_vector(t)) for i, t in enumerate(input)]
        return SimpleNamespace(data=data[::-1], usage=SimpleNamespace(total_tokens=len(input)))


@pytest.fixture(scope="module")
def artifact(catalogue, tmp_path_factory):
    built, embedded = build(catalogue, Counted(), MODEL)
    assert embedded == built["count"]
    path = tmp_path_factory.mktemp("knowledge") / "index.json"
    path.write_text(json.dumps(built), encoding="utf-8")
    return path


def visit_request(catalogue, *said: str, lang="en"):
    """The request the game builds for Margot after the player says `said` (shift 1)."""
    visit = Visit(catalogue, script_for_shift(catalogue, 1), 1, lang)
    for i, text in enumerate(said):
        revision = visit.say(text, i, scripted=False)
        if i < len(said) - 1:
            visit.answer(revision, i)  # the script answers the earlier ones
    return build_request(visit, len(said), uuid.uuid4().hex)


def post(client, request, headers=AUTH, path="/v1/dialogue"):
    return client.post(path, content=request.model_dump_json(), headers=headers)


SAID = {  # a finished visit with Margot (T027)
    "en": ("Did you make that dress yourself?", "I did. I sew in the evenings, it keeps me sane."),
    "ko": ("그 드레스 직접 만드셨어요?", "네, 저녁마다 바느질을 해요. 그게 저를 버티게 해요."),
}


def summary_request(catalogue, lang="en"):
    asked, answered = SAID[lang]
    lines = (Line("you", asked), Line("guest", answered))
    visit = VisitRecord(
        "shift1-margot_hale", 1, "margot_hale", "bees_knees", Outcome.PLEASED, lines,
        ("margot_sews",), mode="live", fact_lines=(("margot_sews", 1),),
    )  # fmt: skip
    return build_summary(visit, [visit], {}, [], catalogue, lang, uuid.uuid4().hex)


def summary_reply(kwargs) -> str:
    data = json.loads(kwargs["input"])
    korean = data["language"] == "ko"
    return json.dumps(
        {
            "summary": "마고가 바느질 이야기를 했다." if korean else "Margot talked about sewing.",
            "memories": [
                {
                    "kind": "said",
                    "speaker": "guest",
                    "text": "저녁마다 바느질을 한다." if korean else "Sews every evening.",
                    "evidence": [data["lines"][-1]["line_id"]],
                    "confirmed": True,
                    "supersedes": None,
                }
            ],
        }
    )


def live_env(**more):
    return {"DEV_TOKEN": TOKEN, "LIVE_AI_ENABLED": "true", "DAILY_BUDGET_USD": "5", **more}


# --- routes, auth, mock mode ---
def test_mock_mode_answers_with_the_authored_lines_and_no_paid_call(catalogue, tmp_path):
    api = TestClient(create_app({"DEV_TOKEN": TOKEN}, artifact=tmp_path / "none.json"))
    assert api.get("/healthz").json() == {"status": "ok"}
    ready = api.get("/readyz")
    assert ready.status_code == 200 and ready.json()["mode"] == "mock"
    assert ready.json()["knowledge"].startswith("cannot read")  # reported, not needed by mock
    request = visit_request(catalogue, "Did you make that dress yourself?")
    answer = post(api, request)
    assert answer.status_code == 200 and answer.json()["mode"] == "mock"
    reply = accept((answer.status_code, answer.content), request, catalogue)
    assert reply.utterance in {
        line.en for line in catalogue.visits["margot_hale_first_visit"].before_serving
    }


@pytest.mark.parametrize(
    "headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": TOKEN}]
)
def test_dialogue_needs_the_developer_token(catalogue, tmp_path, headers):
    api = TestClient(create_app({"DEV_TOKEN": TOKEN}, artifact=tmp_path / "none.json"))
    answer = post(api, visit_request(catalogue, "Hi"), headers)
    assert answer.status_code == 401 and answer.json()["error"] == "UNAUTHORIZED"


def test_no_token_configured_refuses_everyone(catalogue, tmp_path):
    api = TestClient(create_app({}, artifact=tmp_path / "none.json"))
    assert (
        post(api, visit_request(catalogue, "Hi"), {"Authorization": "Bearer "}).status_code == 401
    )


def test_an_oversized_body_is_refused_before_parsing(tmp_path):
    api = TestClient(create_app({"DEV_TOKEN": TOKEN}, artifact=tmp_path / "none.json"))
    answer = api.post("/v1/dialogue", content=b"x" * 70_000, headers=AUTH)
    assert answer.status_code == 400 and answer.json() == {
        "error": "INVALID_CONTEXT",
        "request_id": None,
    }


# --- live mode ---
def test_live_mode_is_not_ready_without_a_matching_artifact(catalogue, tmp_path, artifact):
    fake = FakeOpenAI()
    missing = TestClient(create_app(live_env(), client=fake, artifact=tmp_path / "none.json"))
    assert missing.get("/readyz").status_code == 503
    answer = post(missing, visit_request(catalogue, "Hi"))
    assert answer.status_code == 503 and answer.json()["error"] == "PROVIDER_UNAVAILABLE"
    other = TestClient(
        create_app(live_env(EMBEDDING_MODEL="another"), client=fake, artifact=artifact)
    )
    assert other.get("/readyz").json()["knowledge"] == "made for another model"
    assert fake.calls == [] and fake.embedded == []  # never ungrounded, never paid


def test_live_dialogue_calls_the_model_with_strict_output_and_no_storage(catalogue, artifact):
    fake = FakeOpenAI()
    api = TestClient(create_app(live_env(), client=fake, artifact=artifact))
    assert api.get("/readyz").json()["ready"] is True
    assert fake.embedded == []  # loading the artifact costs nothing
    for lang, said in (
        ("en", "Did you make that dress yourself?"),
        ("ko", "그 드레스 직접 만드셨어요?"),
    ):
        request = visit_request(catalogue, said, lang=lang)
        answer = post(api, request)
        assert answer.status_code == 200 and answer.json()["mode"] == "live"
        assert accept((200, answer.content), request, catalogue).utterance
        call = fake.calls[-1]
        assert call["model"] == "gpt-6.1-terra" and call["store"] is False
        assert call["max_output_tokens"] == 1000 and call["reasoning"] == {"effort": "low"}
        assert call["text"]["format"]["strict"] is True
        context = json.loads(call["input"])
        assert said in {t["text"] for t in context["recent_turns"]}  # the player's words: data
        assert said not in call["instructions"]
        assert "margot_studio" not in call["input"]  # not eligible before serving
        assert fake.embedded[-1] == said  # one query embedding for facts and recipes
    assert len(fake.embedded) == 2


def test_the_daily_budget_stops_paid_calls_before_it_is_passed(catalogue, artifact):
    reserve = worst_case("gpt-6.1-terra", MODEL, 1000)
    assert 0.04 < reserve < 0.05  # 40 000 input and 1 000 output tokens at most
    fake = FakeOpenAI()  # each reply is billed $0.015 (and a few embedding tokens)
    api = TestClient(create_app(live_env(DAILY_BUDGET_USD="0.05"), client=fake, artifact=artifact))
    assert post(api, visit_request(catalogue, "Hi")).status_code == 200
    answer = post(api, visit_request(catalogue, "Hi again"))  # $0.015 + the reserve > $0.05
    assert answer.status_code == 402 and answer.json()["error"] == "BUDGET_EXHAUSTED"
    assert len(fake.calls) == 1
    closed = TestClient(create_app(live_env(DAILY_BUDGET_USD="0"), client=fake, artifact=artifact))
    assert post(closed, visit_request(catalogue, "Hi")).status_code == 402
    assert len(fake.calls) == 1


def test_a_failed_paid_call_keeps_its_whole_reservation(catalogue, artifact):
    fake = FakeOpenAI(status="incomplete")  # billed, but no usable reply
    api = TestClient(create_app(live_env(DAILY_BUDGET_USD="0.1"), client=fake, artifact=artifact))
    assert post(api, visit_request(catalogue, "Hi")).status_code == 503
    assert post(api, visit_request(catalogue, "Hi")).status_code == 503
    assert post(api, visit_request(catalogue, "Hi")).status_code == 402  # 3 x the reserve > $0.1
    assert len(fake.calls) == 2


def test_an_unpriced_model_keeps_live_dialogue_off(catalogue, artifact):
    fake = FakeOpenAI()
    api = TestClient(create_app(live_env(LLM_MODEL="gpt-unknown"), client=fake, artifact=artifact))
    ready = api.get("/readyz")
    assert ready.status_code == 503 and ready.json()["pricing"].startswith(
        "no price for gpt-unknown"
    )
    assert post(api, visit_request(catalogue, "Hi")).status_code == 503 and fake.calls == []


def test_costs_follow_the_published_prices():
    assert cost("gpt-6.1-terra", 1_000_000, 1_000_000) == 6.0
    assert cost(MODEL, 1_000_000) == 0.02
    fake = FakeOpenAI()
    _, billed = metered(lambda: embedder(fake, MODEL)(["gin", "rum"]))
    assert billed == cost(MODEL, 2)


def test_an_input_over_its_bound_is_never_sent(catalogue, monkeypatch):
    monkeypatch.setattr(provider, "MAX_INPUT_BYTES", 1_000)
    fake = FakeOpenAI()
    context = assemble(visit_request(catalogue, "Hi"), catalogue)
    with pytest.raises(provider.ProviderError):
        generator(fake, "gpt-6.1-terra", "low", 1000)(context)
    assert fake.calls == []


def test_the_allowance_limits_a_day_and_requests_at_once():
    day = [date(2026, 12, 2)]
    allowance = Allowance(daily_usd=1.0, reserve_usd=0.4, at_once=1, today=lambda: day[0])
    assert allowance.take() is None
    assert allowance.take() is ErrorCode.RATE_LIMITED  # one at a time
    allowance.settle(0.1)  # billed less than reserved
    assert allowance.take() is None
    allowance.settle(None)  # unknown: the whole reserve counts
    assert allowance.spent == pytest.approx(0.5)
    assert allowance.take() is None  # 0.5 + 0.4 <= 1
    allowance.settle(0.4)
    assert allowance.take() is ErrorCode.BUDGET_EXHAUSTED  # 0.9 + 0.4 > 1
    day[0] = date(2026, 12, 3)
    assert allowance.take() is None  # a new day


# --- T026: playtest codes, testers' allowances, a request sent again ---
def test_a_playtest_code_works_until_it_expires_or_is_removed():
    code, day = new_code(), [date(2026, 12, 16)]
    assert len(code) == 19 and code.count("-") == 3
    entry = f"alice:2026-12-16:{digest(code)}"
    access = Access(TOKEN, f"not an entry, dev:x:y, {entry}", today=lambda: day[0])
    assert access.tester(f"Bearer {code}") == "alice"
    assert access.tester(f"Bearer {code.lower().replace('-', ' ')}") == "alice"  # as typed
    assert access.tester(f"Bearer {TOKEN}") == DEV
    assert access.tester("Bearer WRONG-CODE") is None and access.tester(code) is None
    day[0] = date(2026, 12, 17)  # past its last day
    assert access.tester(f"Bearer {code}") is None
    assert Access(TOKEN, "").tester(f"Bearer {code}") is None  # its entry removed: revoked


def test_the_code_command_prints_a_code_and_the_entry_for_it(capsys):
    make_code(["alice", "--days", "14"])
    lines = capsys.readouterr().out.splitlines()
    code, entry = lines[0].rsplit(" ", 1)[1], lines[-1]
    assert entry.startswith("alice:") and code not in entry  # only its hash is kept
    assert Access("", entry).tester(f"Bearer {code}") == "alice"


def test_the_game_can_check_a_code_and_talk_with_it(catalogue, tmp_path):
    code = new_code()
    env = {"DEV_TOKEN": TOKEN, "PLAYTEST_CODES": f"alice:2999-01-01:{digest(code)}"}
    api = TestClient(create_app(env, artifact=tmp_path / "none.json"))
    bearer = {"Authorization": f"Bearer {code}"}
    assert api.get("/v1/auth", headers=bearer).status_code == 200
    assert api.get("/v1/auth", headers=AUTH).status_code == 200
    assert api.get("/v1/auth", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert post(api, visit_request(catalogue, "Hi"), bearer).status_code == 200


def test_each_tester_spends_at_most_their_allowance(catalogue, artifact):
    code = new_code()
    bearer = {"Authorization": f"Bearer {code}"}
    env = live_env(PLAYTEST_CODES=f"alice:2999-01-01:{digest(code)}", TESTER_DAILY_USD="0.05")
    fake = FakeOpenAI()  # each reply is billed about $0.015
    api = TestClient(create_app(env, client=fake, artifact=artifact))
    assert post(api, visit_request(catalogue, "Hi"), bearer).status_code == 200
    answer = post(api, visit_request(catalogue, "Hi again"), bearer)  # $0.015 + reserve > $0.05
    assert answer.status_code == 402 and answer.json()["error"] == "BUDGET_EXHAUSTED"
    assert post(api, visit_request(catalogue, "Hi")).status_code == 200  # the developer's own
    assert len(fake.calls) == 2

    allowance = Allowance(1.0, 0.4, 2, tester_usd=0.5)
    assert allowance.take("alice") is None
    assert allowance.take("alice") is ErrorCode.BUDGET_EXHAUSTED  # 0.8 > 0.5
    assert allowance.take("bob") is None  # another tester's own allowance
    allowance.settle(0.1, "alice")
    assert allowance.by == {"alice": pytest.approx(0.1), "bob": pytest.approx(0.4)}


def test_a_request_sent_again_gets_the_same_reply_at_no_cost(catalogue, artifact):
    fake = FakeOpenAI()
    api = TestClient(create_app(live_env(), client=fake, artifact=artifact))
    request = visit_request(catalogue, "Hi")
    first, again = post(api, request), post(api, request)  # the game's Retry: the same request
    assert first.status_code == again.status_code == 200 and first.content == again.content
    assert len(fake.calls) == 1
    changed = request.model_copy(update={"recent_turns": request.recent_turns[:1]})
    answer = post(api, changed)  # the same ID with another body
    assert answer.status_code == 400 and answer.json()["error"] == "INVALID_CONTEXT"
    assert len(fake.calls) == 1

    failing = FakeOpenAI(status="incomplete")  # a failed request is not kept: Retry asks again
    api = TestClient(create_app(live_env(), client=failing, artifact=artifact))
    assert post(api, request).status_code == post(api, request).status_code == 503
    assert len(failing.calls) == 2


def test_the_ledger_waits_for_a_request_in_flight_and_keeps_replies_a_while():
    async def scenario():
        now, calls, gate = [0.0], [], asyncio.Event()
        ledger = Ledger(ttl_s=600, clock=lambda: now[0])

        async def answer():
            calls.append(1)
            await gate.wait()
            return 200, b"reply"

        body = json.dumps({"request_id": "a" * 32}).encode()
        first = asyncio.ensure_future(ledger.once("alice", body, answer))
        second = asyncio.ensure_future(ledger.once("alice", body, answer))
        await asyncio.sleep(0)
        gate.set()
        assert await first == await second == (200, b"reply") and len(calls) == 1
        assert await ledger.once("bob", body, answer) == (200, b"reply")  # each tester's own
        now[0] = 599
        await ledger.once("alice", body, answer)
        assert len(calls) == 2  # still kept
        now[0] = 600
        await ledger.once("alice", body, answer)
        assert len(calls) == 3  # forgotten after 10 minutes: answered anew
        other = json.dumps({"request_id": "a" * 32, "more": 1}).encode()
        assert (await ledger.once("alice", other, answer))[0] == 400
        assert await ledger.once("alice", b"not json", answer) == (200, b"reply")  # unchecked
        assert len(calls) == 4

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("fake", "code"),
    [
        (FakeOpenAI(status="incomplete"), "PROVIDER_UNAVAILABLE"),  # cut off at the token limit
        (FakeOpenAI(refuse=True), "PROVIDER_UNAVAILABLE"),
        (FakeOpenAI(reply=lambda kwargs: "not json"), "INVALID_RESPONSE"),
        (
            FakeOpenAI(reply=lambda kwargs: FakeOpenAI.say_hello({"input": '{"language": "ko"}'})),
            "INVALID_RESPONSE",
        ),
    ],
)
def test_an_unusable_model_reply_is_a_code(catalogue, artifact, fake, code):
    api = TestClient(create_app(live_env(), client=fake, artifact=artifact))
    answer = post(api, visit_request(catalogue, "Hi"))  # English save; the last fake says Korean
    assert answer.json() == {"error": code, "request_id": answer.json()["request_id"]}


def test_logs_hold_no_dialogue(catalogue, artifact, caplog):
    secret = "my sister's wedding is a secret"
    fake = FakeOpenAI()
    api = TestClient(create_app(live_env(), client=fake, artifact=artifact))
    with caplog.at_level(logging.DEBUG):
        assert post(api, visit_request(catalogue, secret)).status_code == 200
    assert "tokens" in caplog.text
    assert secret not in caplog.text and "Hello there" not in caplog.text


# --- the reply schema ---
def test_the_reply_schema_allows_only_this_turns_choices(catalogue):
    request = visit_request(catalogue, "A Gin Rickey, perhaps?")
    context = assemble(request, catalogue)
    schema = reply_schema(context)
    fields = schema["properties"]
    assert schema["additionalProperties"] is False and schema["required"] == list(fields)
    candidates = [c.recipe_id for c in context.candidate_recipes]
    assert fields["order_proposal"]["anyOf"][1]["properties"]["recipe_id"]["enum"] == candidates
    assert set(fields["new_revelations"]["items"]["enum"]) == {
        f.fact_id for f in context.facts if not f.told
    }
    assert fields["expression_id"]["enum"] == list(context.allowed_expression_ids)
    bare = context.model_copy(update={"candidate_recipes": (), "facts": ()})
    fields = reply_schema(bare)["properties"]
    assert fields["order_proposal"] == {"type": "null"} and "order" not in fields["intent"]["enum"]
    assert fields["new_revelations"]["maxItems"] == 0
    reply = DialogueReply(utterance="Hi.", expression_id="neutral", intent="chat")
    assert set(reply.model_dump()) == {*fields, "requests"}  # the schema and the contract agree
    assert "requests" not in fields  # nothing offered (Margot's is a recommendation): no field
    theo = catalogue.visits["theo_park_first_visit"]  # a named Daiquiri (T033B)
    visit = Visit(catalogue, theo, 2, "en")
    visit.say("Congratulations!", 0, scripted=False)
    asking = assemble(build_request(visit, 1, uuid.uuid4().hex), catalogue)
    named = reply_schema(asking)["properties"]  # he named his Daiquiri: he may switch to
    offered = named["order_proposal"]["anyOf"][1]["properties"]["recipe_id"]["enum"]
    assert "daiquiri" not in offered and offered  # another suggested drink, never his own
    assert named["intent"]["enum"] == ["chat", "order", "finish_visit"]
    asks = reply_schema(asking)["properties"]["requests"]
    assert asks["maxItems"] == 1 and len(asks["items"]["anyOf"]) == len(asking.ask_options)
    first = asking.ask_options[0].request  # each option exactly: its kind, way and IDs
    assert asks["items"]["anyOf"][0]["properties"] == {
        "kind": {"type": "string", "enum": [first.kind]},
        "way": {"type": "string", "enum": [first.way]},
        "ingredient_id": {"type": "string", "enum": [first.ingredient_id]},
        "volume_ul": {"type": "null"},
    }


def test_a_line_the_game_calls_for_is_only_talk(catalogue):
    """T033C: a question, nudge, reaction or discard remark (`cue`): chat, no order and no
    request in its schema; the instructions say what each one is for."""
    visit = Visit(catalogue, catalogue.visits["theo_park_first_visit"], 2, "en", stage="stranger")
    visit.say("Congratulations!", 0, scripted=False)
    for cue in ("question", "nudge", "reaction", "discarded", "farewell"):
        context = assemble(build_request(visit, 1, uuid.uuid4().hex, cue=cue), catalogue)
        fields = reply_schema(context)["properties"]
        assert fields["intent"]["enum"] == ["chat"] and fields["order_proposal"] == {"type": "null"}
        assert "requests" not in fields and json.loads(render(context)[1])["cue"] == cue
    instructions = render(context)[0]
    assert PROMPT_VERSION == "customer_dialogue_v8" and "`asked_before`" in instructions
    cues = ("reply", "question", "nudge", "reaction", "discarded", "greeting", "farewell")
    assert all(f'"{cue}"' in instructions for cue in cues)
    # a returning guest's greeting orders a drink offered, or none; never leaves or asks
    earlier = VisitRecord("shift1-theo_park", 1, "theo_park", "daiquiri", Outcome.PLEASED)
    back = Visit(
        catalogue, catalogue.visits["theo_park_return"], 2, "en", 0, [earlier],
        stage="acquaintance", arriving=True,
    )  # fmt: skip
    context = assemble(build_request(back, 0, uuid.uuid4().hex, cue="greeting"), catalogue)
    fields = reply_schema(context)["properties"]
    assert fields["intent"]["enum"] == ["chat", "order"] and "requests" not in fields
    offered = fields["order_proposal"]["anyOf"][1]["properties"]["recipe_id"]["enum"]
    assert offered[0] == "daiquiri" and json.loads(render(context)[1])["last_drink"] == "Daiquiri"


def test_the_generator_sends_the_versioned_instructions(catalogue):
    fake = FakeOpenAI()
    context = assemble(visit_request(catalogue, "Hi"), catalogue)
    generator(fake, "gpt-6.1-terra", "none", 300)(context)
    instructions, data = render(context)
    assert fake.calls[0]["instructions"] == instructions and fake.calls[0]["input"] == data


def test_the_embedder_keeps_input_order():
    fake = FakeOpenAI()
    vectors = embedder(fake, MODEL)(["gin", "rum", "tea"])
    assert vectors == [fake_vector(t) for t in ("gin", "rum", "tea")]  # the API's order is shuffled


# --- the artifact ---
def test_loading_checks_the_artifact(catalogue, artifact):
    good = read(artifact, catalogue, MODEL)
    check(good, catalogue, MODEL)

    def broken(**change):
        bad = json.loads(json.dumps(good)) | change
        with pytest.raises(ArtifactError):
            check(bad, catalogue, MODEL)

    broken(model="another")
    broken(dimensions=1536)
    broken(content_version=0)
    broken(count=good["count"] + 1)
    tampered = json.loads(json.dumps(good["records"]))
    tampered[0]["text"] = "Margot secretly hates gin."
    broken(records=tampered)  # the checksum no longer matches


def test_an_artifact_for_older_content_is_stale(catalogue, artifact):
    good = read(artifact, catalogue, MODEL)
    margot = catalogue.characters["margot_hale"]
    sews = Fact(fact_id="margot_sews", text=Localized(en="Knits scarves.", ko="목도리를 뜬다."))
    edited = margot.model_copy(
        update={
            "stable_facts": tuple(
                sews if f.fact_id == "margot_sews" else f for f in margot.stable_facts
            )
        }
    )
    changed = dataclasses.replace(
        catalogue, characters=catalogue.characters | {"margot_hale": edited}
    )
    with pytest.raises(ArtifactError, match="stale"):
        check(good, changed, MODEL)
    embed = Counted()
    rebuilt, embedded = build(changed, embed, MODEL, good)
    assert embedded == 2 and embed.texts == [
        "Knits scarves.",
        "목도리를 뜬다.",
    ]  # only what changed
    check(rebuilt, changed, MODEL)
    assert build(changed, Counted(), "another-model", rebuilt)[1] == rebuilt["count"]  # all again


def test_the_shipped_artifact_matches_the_content_if_present(catalogue):
    if not ARTIFACT.exists():
        pytest.skip("knowledge/index.json is not built yet (python -m app.knowledge)")
    read(ARTIFACT, catalogue, os.environ.get("EMBEDDING_MODEL", MODEL))


# --- vector retrieval ---
@pytest.fixture(scope="module")
def knowledge(artifact, catalogue):
    embed = Counted()
    return Knowledge(read(artifact, catalogue, MODEL), embed), embed


def facts_for(catalogue, character_id, lang, served=False):
    return [
        GuestFact(fact_id=f.fact_id, text=getattr(f.text, lang), told=False)
        for f in eligible_facts(catalogue, character_id, served)
    ]


def test_retrieval_ranks_eligible_facts_in_both_languages(catalogue, knowledge):
    index, _ = knowledge
    for lang, ask in (
        ("en", "Did you make that dress yourself?"),
        ("ko", "그 드레스를 직접 만드셨어요?"),
    ):
        hits = index.retrieve(ask, lang, facts_for(catalogue, "margot_hale", lang), 4)
        assert hits[0].fact_id == "margot_sews"


def test_an_ineligible_fact_is_never_found_even_when_asked_for(catalogue, knowledge):
    index, _ = knowledge
    studio = catalogue.characters["margot_hale"].facts["margot_studio"].text.en
    eligible = facts_for(catalogue, "margot_hale", "en")
    assert "margot_studio" not in {f.fact_id for f in eligible}
    hits = index.retrieve(studio, "en", eligible, 4)  # the query is the secret's own words
    assert "margot_studio" not in {f.fact_id for f in hits}


def test_recipe_matching_stays_within_the_available_recipes(catalogue, knowledge):
    index, _ = knowledge
    unlocked = [r for r, d in catalogue.recipes.items() if d.unlock_level == 1]
    assert index.match("A gin rickey with lime", "en", unlocked) == "gin_rickey"
    negroni = catalogue.recipes["negroni"]
    assert negroni.unlock_level > 1
    assert index.match(negroni.name.en, "en", unlocked) in unlocked  # never the locked one
    assert index.match("A gin rickey", "en", []) is None


def test_nothing_said_costs_no_embedding(catalogue, knowledge):
    index, embed = knowledge
    before = len(embed.texts)
    facts = facts_for(catalogue, "margot_hale", "en")
    assert index.retrieve("", "en", facts, 4) == facts[:4]
    assert index.match("  ", "en", ["gin_rickey"]) is None
    assert len(embed.texts) == before


def test_assembled_context_uses_the_vector_search(catalogue, knowledge):
    index, _ = knowledge
    request = visit_request(catalogue, "Something with gin and lime, maybe a rickey?")
    context = assemble(request, catalogue, index.retrieve, index.match)
    assert "gin_rickey" in {c.recipe_id for c in context.candidate_recipes}


# --- paid checks, only when asked ---
paid = pytest.mark.skipif(
    not (os.environ.get("BAR_CADENZA_LIVE_TESTS") == "1" and os.environ.get("OPENAI_API_KEY")),
    reason="paid: set BAR_CADENZA_LIVE_TESTS=1 and OPENAI_API_KEY",
)


@paid
def test_live_bilingual_retrieval_with_real_embeddings(catalogue):
    from openai import OpenAI

    client = OpenAI(api_key=os.environ["OPENAI_API_KEY"], timeout=30, max_retries=0)
    index = Knowledge(read(ARTIFACT, catalogue, MODEL), embedder(client, MODEL))
    for lang, ask in (
        ("en", "Did you make that dress yourself?"),
        ("ko", "그 드레스 직접 만드셨어요?"),
    ):
        assert (
            index.retrieve(ask, lang, facts_for(catalogue, "margot_hale", lang), 1)[0].fact_id
            == "margot_sews"
        )


@paid
def test_live_dialogue_in_korean_and_english(catalogue):
    env = live_env(OPENAI_API_KEY=os.environ["OPENAI_API_KEY"], DAILY_BUDGET_USD="0.2")
    env |= {k: os.environ[k] for k in ("LLM_MODEL", "EMBEDDING_MODEL") if k in os.environ}
    api = TestClient(create_app(env))
    for lang, said in (
        ("en", "Did you make that dress yourself?"),
        ("ko", "그 드레스 직접 만드셨어요?"),
    ):
        request = visit_request(catalogue, said, lang=lang)
        answer = post(api, request)
        assert answer.status_code == 200, answer.json()
        reply = accept((200, answer.content), request, catalogue)
        print(lang, reply.model_dump_json())


# --- memory summaries (T027) ---
def test_mock_summaries_need_the_token_and_answer_with_evidence(catalogue, tmp_path):
    api = TestClient(create_app({"DEV_TOKEN": TOKEN}, artifact=tmp_path / "none.json"))
    request = summary_request(catalogue)
    path = "/v1/memory/summarize"
    assert post(api, request, {}, path).status_code == 401
    answer = post(api, request, path=path)
    assert answer.status_code == 200 and answer.json()["mode"] == "mock"
    reply = accept_summary((200, answer.content), request)
    assert reply.memories[0].evidence == ("shift1-margot_hale#1",)


def test_live_summaries_use_a_strict_schema_and_are_checked(catalogue, artifact):
    fake = FakeOpenAI(reply=summary_reply)
    api = TestClient(create_app(live_env(), client=fake, artifact=artifact))
    path = "/v1/memory/summarize"
    for lang in ("en", "ko"):
        request = summary_request(catalogue, lang)
        answer = post(api, request, path=path)
        assert answer.status_code == 200, answer.json()
        assert accept_summary((200, answer.content), request).memories[0].confirmed
        call = fake.calls[-1]
        assert call["store"] is False and call["text"]["format"]["strict"] is True
        assert call["text"]["format"]["name"] == "memory_update"
        evidence = call["text"]["format"]["schema"]["properties"]["memories"]["items"]
        assert evidence["properties"]["evidence"]["items"]["enum"] == [
            "shift1-margot_hale#0",
            "shift1-margot_hale#1",
        ]
        assert SAID[lang][1] not in call["instructions"]  # the conversation is data
    assert fake.embedded == []  # a summary needs no retrieval

    def wrong_line(kwargs):
        reply = json.loads(summary_reply(kwargs))
        reply["memories"][0]["evidence"] = ["another-visit#3"]
        return json.dumps(reply)

    fake.reply = wrong_line
    answer = post(api, summary_request(catalogue), path=path)
    assert answer.status_code == 502 and answer.json()["error"] == "INVALID_RESPONSE"


@paid
def test_live_summary_in_korean_and_english(catalogue):
    env = live_env(OPENAI_API_KEY=os.environ["OPENAI_API_KEY"], DAILY_BUDGET_USD="0.2")
    env |= {k: os.environ[k] for k in ("LLM_MODEL", "EMBEDDING_MODEL") if k in os.environ}
    api = TestClient(create_app(env))
    for lang in ("en", "ko"):
        request = summary_request(catalogue, lang)
        answer = post(api, request, path="/v1/memory/summarize")
        assert answer.status_code == 200, answer.json()
        print(lang, accept_summary((200, answer.content), request).model_dump_json())


# --- returning guests (T028) ---
RETURN = {  # what Margot remembers of her first visit, and the bartender's welcome
    "en": (
        "Margot, a call-center team lead who sews her own dresses, came in after a double shift"
        " and wondered aloud about opening a small dress studio.",
        "The bartender promised to make her something new next time.",
        "Welcome back! How did the studio idea go?",
    ),
    "ko": (
        "콜센터 팀장이자 드레스를 직접 짓는 마고가 연장 근무 후 들러, 작은 드레스 작업실을 열까"
        " 고민 중이라고 이야기했다.",
        "바텐더가 다음에는 새로운 걸 만들어 주겠다고 약속했다.",
        "다시 오셨네요! 작업실 생각은 어떻게 됐어요?",
    ),
}


def return_request(catalogue, lang):
    summary, promise, said = RETURN[lang]
    told = ("margot_team_lead", "margot_sews", "margot_studio")
    earlier = VisitRecord(
        "shift1-margot_hale", 1, "margot_hale", "bees_knees", Outcome.PLEASED, (), told
    )
    visit = Visit(catalogue, catalogue.visits["margot_hale_return"], 3, lang, earlier=[earlier])
    visit.say(said, 0, scripted=False)
    eid = earlier.encounter_id
    item = MemoryItem(
        f"{eid}:ai:0", "margot_hale", eid, "promise", "bartender", promise, (f"{eid}#5",)
    )
    return build_request(visit, 0, uuid.uuid4().hex, memory=(summary, [item]))


@paid
def test_live_return_visit_in_korean_and_english(catalogue):
    env = live_env(OPENAI_API_KEY=os.environ["OPENAI_API_KEY"], DAILY_BUDGET_USD="0.2")
    env |= {k: os.environ[k] for k in ("LLM_MODEL", "EMBEDDING_MODEL") if k in os.environ}
    api = TestClient(create_app(env))
    for lang in ("en", "ko"):
        request = return_request(catalogue, lang)
        answer = post(api, request)
        assert answer.status_code == 200, answer.json()
        assert answer.json()["prompt_version"] == PROMPT_VERSION
        print(lang, accept((200, answer.content), request, catalogue).model_dump_json())


@paid
def test_live_guest_requests_stay_in_what_was_offered(catalogue):
    """T033B: Theo's Daiquiri and Finn's Moscow Mule, the bartender inviting a change, in
    both languages; every reply passes both sides' checks, a request only from the offer."""
    env = live_env(OPENAI_API_KEY=os.environ["OPENAI_API_KEY"], DAILY_BUDGET_USD="0.3")
    env |= {k: os.environ[k] for k in ("LLM_MODEL", "EMBEDDING_MODEL") if k in os.environ}
    api = TestClient(create_app(env))
    said = {
        "en": (
            "Evening! What can I get you?",
            "Anything you'd like different tonight? I can tweak it.",
        ),
        "ko": (
            "어서 오세요! 뭘로 드릴까요?",
            "오늘은 뭐 바꿔 드릴 것 있어요? 입맛대로 맞춰 드릴게요.",
        ),
    }
    asked = 0
    for script in ("theo_park_first_visit", "finn_dune_first_visit"):
        for lang, lines in said.items():
            visit = Visit(catalogue, catalogue.visits[script], 1, lang)
            for i, text in enumerate(lines):
                revision = visit.say(text, i * 10**9, scripted=False)
                request = build_request(visit, i * 10**9, uuid.uuid4().hex)
                answer = post(api, request)
                assert answer.status_code == 200, answer.json()
                reply = accept((200, answer.content), request, catalogue)  # the game's checks
                visit.answer(revision, i * 10**9 + 1, reply)
                asked += len(reply.requests)
                print(script, lang, reply.utterance, [a.model_dump() for a in reply.requests])
            print(script, lang, "kept:", [a.model_dump() for a in visit.order.adjustments])
    print("requests made:", asked)


@paid
def test_live_a_named_guest_switches_to_the_bartenders_suggestion(catalogue):
    """The user's request 2026-12-07: Margot back for her Gimlet; the bartender suggests a
    Gin Rickey and, once she agrees, her order is the Gin Rickey."""
    env = live_env(OPENAI_API_KEY=os.environ["OPENAI_API_KEY"], DAILY_BUDGET_USD="0.2")
    env |= {k: os.environ[k] for k in ("LLM_MODEL", "EMBEDDING_MODEL") if k in os.environ}
    api = TestClient(create_app(env))
    said = {
        "en": (
            "How about a Gin Rickey tonight instead? Light and tart.",
            "Great, I'll make the Gin Rickey then!",
        ),
        "ko": (
            "오늘은 대신 진 리키 어떠세요? 가볍고 상큼해요.",
            "좋아요, 그럼 진 리키로 만들어 드릴게요!",
        ),
    }
    first = VisitRecord(
        "shift1-margot_hale", 1, "margot_hale", "gimlet", Outcome.PLEASED, mode="live"
    )
    for lang, lines in said.items():
        visit = Visit(catalogue, catalogue.visits["margot_hale_return"], 2, lang, earlier=[first])
        for i, text in enumerate(lines):
            revision = visit.say(text, i * 10**9, scripted=False)
            request = build_request(visit, i * 10**9, uuid.uuid4().hex)
            answer = post(api, request)
            assert answer.status_code == 200, answer.json()
            reply = accept((200, answer.content), request, catalogue)
            visit.answer(revision, i * 10**9 + 1, reply)
            proposal = reply.order_proposal.recipe_id if reply.order_proposal else None
            print(lang, reply.intent, proposal, reply.utterance)
        print(lang, "order:", visit.order.recipe_id)


# --- rapport (T029) ---
def rapport_reply(kwargs, at=1) -> str:
    data = json.loads(kwargs["input"])
    note = "드레스 이야기를 잘 들어 줬어요." if data["language"] == "ko" else "You listened."
    judged = {"evidence": [data["lines"][at]["line_id"]], "note": note, "level": 3}
    names = ("attention", "relevance", "boundaries", "continuity", "respect")
    return json.dumps(dict.fromkeys(names, None) | {"attention": judged, "respect": judged})


def test_the_mock_judges_neutrally_and_needs_the_token(catalogue, tmp_path):
    api = TestClient(create_app({"DEV_TOKEN": TOKEN}, artifact=tmp_path / "none.json"))
    request = rapport_request(CASES["dismissive"], "en", catalogue)
    assert post(api, request, {}, "/v1/evaluate").status_code == 401
    answer = post(api, request, path="/v1/evaluate")
    assert answer.status_code == 200 and answer.json()["mode"] == "mock"
    assert assess(accept_rapport((200, answer.content), request), catalogue.balance).score == 50


def test_live_rapport_uses_a_strict_schema_and_is_checked(catalogue, artifact):
    fake = FakeOpenAI(reply=rapport_reply)
    api = TestClient(create_app(live_env(), client=fake, artifact=artifact))
    for lang in ("en", "ko"):
        request = rapport_request(CASES["manipulation"], lang, catalogue)
        answer = post(api, request, path="/v1/evaluate")
        assert answer.status_code == 200, answer.json()
        assert answer.json()["prompt_version"] == "rapport_evaluation_v1"
        reply = accept_rapport((200, answer.content), request)
        assert assess(reply, catalogue.balance).score == 75
        call = fake.calls[-1]
        form = call["text"]["format"]
        assert call["store"] is False and form["strict"] is True and form["name"] == "rapport"
        level = form["schema"]["properties"]["attention"]["anyOf"][1]["properties"]
        said = [line.line_id for line in request.lines if line.speaker == "bartender"]
        assert level["evidence"]["items"]["enum"] == said and level["level"]["enum"] == [
            0,
            1,
            2,
            3,
            4,
        ]
        assert request.lines[1].text not in call["instructions"]  # the conversation is data
    assert fake.embedded == []
    calls = len(fake.calls)
    assert post(api, request, path="/v1/evaluate").content == answer.content
    assert len(fake.calls) == calls  # the same request again costs nothing
    fake.reply = lambda kwargs: rapport_reply(kwargs, at=0)  # the guest's line
    answer = post(api, rapport_request(CASES["manipulation"], "en", catalogue), path="/v1/evaluate")
    assert answer.status_code == 502 and answer.json()["error"] == "INVALID_RESPONSE"


@paid
def test_live_rapport_calibration(catalogue, caplog):
    """Every calibration conversation in both languages, CALIBRATION_RUNS times (3), at most $1
    in all: each run against what the case expects, and the spread between runs."""
    env = live_env(OPENAI_API_KEY=os.environ["OPENAI_API_KEY"], DAILY_BUDGET_USD="1")
    env |= {k: os.environ[k] for k in ("LLM_MODEL", "EMBEDDING_MODEL") if k in os.environ}
    runs = int(os.environ.get("CALIBRATION_RUNS", "3"))
    api = TestClient(create_app(env))
    caplog.set_level(logging.INFO, logger="bar_cadenza.backend")
    problems, scores = [], {}
    for case in CASES.values():
        for lang in ("en", "ko"):
            for run in range(runs):
                request = rapport_request(case, lang, catalogue)
                answer = post(api, request, path="/v1/evaluate")
                where = f"{case['id']} {lang} #{run + 1}"
                if answer.status_code != 200:
                    problems.append(f"{where}: {answer.json()['error']}")
                    continue
                reply = accept_rapport((200, answer.content), request)
                rapport = assess(reply, catalogue.balance)
                scores.setdefault((case["id"], lang), []).append(rapport.score)
                problems += [f"{where}: {miss}" for miss in misses(case, rapport)]
                levels = {name: judged and judged.level for name, judged in reply}
                print(where, rapport.score, rapport.band, levels)
                for name, judged in reply:
                    if judged is not None and run == 0:
                        print("   ", name, judged.level, judged.note)
    for (cid, lang), found in scores.items():
        if other := CASES[cid].get("higher_than"):
            beaten = scores.get((other, lang), [])
            if min(s or 0 for s in found) <= max((s or 0 for s in beaten), default=0):
                problems.append(f"{cid} {lang}: {found}, not over {other} {beaten}")
        print(cid, lang, found)
    billed = [float(m) for m in re.findall(r"billed \$([\d.]+)", caplog.text)]
    tokens = [int(m) for m in re.findall(r"rapport tokens: \d+ in, (\d+) out", caplog.text)]
    print(f"{len(billed)} calls, ${sum(billed):.4f}; most output tokens {max(tokens, default=0)}")
    assert not problems, "\n".join(problems)


@paid
def test_live_lines_the_game_calls_for(catalogue):
    """T033C round 4 (D057): Margot, a stranger, in both languages: two questions of her own (the
    second after the first is answered: not the same), a nudge, a discard remark and reactions
    to a drink that pleased her and one badly made; each passes both sides' checks."""
    env = live_env(OPENAI_API_KEY=os.environ["OPENAI_API_KEY"], DAILY_BUDGET_USD="0.3")
    env |= {k: os.environ[k] for k in ("LLM_MODEL", "EMBEDDING_MODEL") if k in os.environ}
    api = TestClient(create_app(env))
    said = {
        "en": ("Evening! Long day?", "About three years now. I like the quiet nights."),
        "ko": ("어서 오세요! 하루 길었어요?", "삼 년쯤 됐어요. 조용한 밤이 좋더라고요."),
    }
    for lang, (hello, answer) in said.items():
        script = catalogue.visits["margot_hale_first_visit"]
        visit = Visit(catalogue, script, 1, lang, stage="stranger")
        visit.say(hello, 0)
        visit.update(2 * 10**9)  # her written reply

        def line(cue, drink=None):
            request = build_request(visit, 3 * 10**9, uuid.uuid4().hex, cue=cue)
            if drink:
                request = request.model_copy(update={"drink": drink})
            reply = post(api, request)
            assert reply.status_code == 200, reply.json()
            text = accept((200, reply.content), request, catalogue).utterance
            print(lang, cue, drink.outcome if drink else "", text)
            return text

        first = line("question")
        visit.lines.append(Line("guest", first))
        visit.say(answer, 3 * 10**9)
        visit.lines.append(Line("guest", line("reply")))
        assert line("question") != first
        line("nudge")
        line("discarded")
        poured = {"gin": 60, "lime_juice": 15, "simple_syrup": 15}
        for outcome in (Outcome.PLEASED, Outcome.POORLY_MADE):
            line("reaction", DrinkSnapshot(stage="served", poured_ml=poured, outcome=outcome))


@paid
def test_live_greetings_choose_the_order_and_farewells_say_goodbye(catalogue):
    """T033C round 5 (D057): returning guests greet and order from what they remember, in
    both languages: Margot, whose Gimlet pleased her, once as is and once having said she
    wanted to try something new next time; Theo after his Daiquiri. Then Margot's farewell.
    Each passes both sides' checks; what they ordered is printed for review."""
    env = live_env(OPENAI_API_KEY=os.environ["OPENAI_API_KEY"], DAILY_BUDGET_USD="0.3")
    env |= {k: os.environ[k] for k in ("LLM_MODEL", "EMBEDDING_MODEL") if k in os.environ}
    api = TestClient(create_app(env))
    new = {
        "en": "Margot said she wants to try something new next time instead of her usual.",
        "ko": "마고는 다음에는 늘 마시던 것 말고 새로운 걸 마셔 보고 싶다고 말했다.",
    }
    served = {"en": "Served {drink}: pleased", "ko": "{drink} 제공: pleased"}

    def greet(guest, script, lang, recipe, drink, *more):
        eid = f"shift1-{guest}"
        earlier = VisitRecord(eid, 1, guest, recipe, Outcome.PLEASED, (), ())
        visit = Visit(
            catalogue, catalogue.visits[script], 2, lang, 0, [earlier],
            stage="acquaintance", arriving=True,
        )  # fmt: skip
        items = [
            MemoryItem(f"{eid}:served", guest, eid, "event", "game",
                       served[lang].format(drink=drink), (eid,)),
            *(MemoryItem(f"{eid}:ai:{n}", guest, eid, "said", "guest", text, (f"{eid}#2",))
              for n, text in enumerate(more)),
        ]  # fmt: skip
        request = build_request(visit, 0, uuid.uuid4().hex, memory=("", items), cue="greeting")
        answer = post(api, request)
        assert answer.status_code == 200, answer.json()
        reply = accept((200, answer.content), request, catalogue)
        ordered = reply.order_proposal.recipe_id if reply.order_proposal else "a recommendation"
        print(guest, lang, f"[{ordered}]", reply.utterance)
        visit.arrive(reply, 0)
        return visit

    for lang in ("en", "ko"):
        gimlet = "Gimlet" if lang == "en" else "김렛"
        margot = greet("margot_hale", "margot_hale_return", lang, "gimlet", gimlet)
        greet("margot_hale", "margot_hale_return", lang, "gimlet", gimlet, new[lang])
        daiquiri = "Daiquiri" if lang == "en" else "다이키리"
        greet("theo_park", "theo_park_return", lang, "daiquiri", daiquiri)
        margot.say("Safe home! See you next week." if lang == "en" else "조심히 가세요!", 1)
        request = build_request(margot, 2, uuid.uuid4().hex, cue="farewell")
        answer = post(api, request)
        assert answer.status_code == 200, answer.json()
        print("farewell", lang, accept((200, answer.content), request, catalogue).utterance)


@paid
def test_live_nudges_pick_up_the_talk_and_questions_are_not_asked_again(catalogue):
    """After the live play 2026-12-07 (the user's request; prompt v8): Margot's and Theo's
    nudges, after a little talk, in both languages (printed for review: a thread picked up,
    not "no rush"); then Margot, with three of her questions from earlier visits sent, asks
    three in a row: none of those, nor one already asked tonight."""
    env = live_env(OPENAI_API_KEY=os.environ["OPENAI_API_KEY"], DAILY_BUDGET_USD="0.3")
    env |= {k: os.environ[k] for k in ("LLM_MODEL", "EMBEDDING_MODEL") if k in os.environ}
    api = TestClient(create_app(env))
    talk = {
        "en": ("Evening! Long day?", "Ha, I know that feeling. Mine was all spreadsheets."),
        "ko": ("어서 오세요! 오늘 하루 길었어요?", "그 기분 알아요. 저는 하루 종일 엑셀만 봤어요."),
    }
    before = {
        "en": (
            "How has your evening been so far?",
            "Do you have a favorite way to unwind after a shift?",
            "What do you enjoy most about working behind the bar?",
        ),
        "ko": (
            "오늘 저녁은 지금까지 어땠어요?",
            "일 마치고 나면 바텐더님은 어떻게 쉬세요?",
            "바 뒤에서 일하는 게 제일 좋은 점이 뭐예요?",
        ),
    }

    def line(visit, cue):
        request = build_request(visit, 10**10, uuid.uuid4().hex, cue=cue)
        answer = post(api, request)
        assert answer.status_code == 200, answer.json()
        return accept((200, answer.content), request, catalogue).utterance

    for lang, (hello, more) in talk.items():
        for script in ("margot_hale_first_visit", "theo_park_first_visit"):
            visit = Visit(catalogue, catalogue.visits[script], 1, lang, stage="stranger")
            for n, said in enumerate((hello, more)):
                visit.say(said, n * 10**9)
                visit.update(n * 10**9 + 2 * 10**9)  # the written reply
            print(script.split("_first")[0], lang, "nudge:", line(visit, "nudge"))
        met = VisitRecord("shift1-margot_hale", 1, "margot_hale", "gimlet", Outcome.PLEASED)
        casual = catalogue.visits["margot_hale_casual"]
        visit = Visit(catalogue, casual, 2, lang, 0, [met], stage="stranger")
        visit.asked_before = before[lang]
        visit.say(hello, 0)
        visit.update(2 * 10**9)
        asked = []
        for answer in ("Not bad at all, thanks.", "Honestly, a long walk home.", ""):
            question = line(visit, "question")
            print("margot", lang, "question:", question)
            assert question not in (*before[lang], *asked)
            asked.append(question)
            visit.lines.append(Line("guest", question))
            if answer:
                visit.lines.append(Line("you", answer))
