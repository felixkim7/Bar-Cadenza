"""T025 on the game's side (D036): the visit applies a validated reply from the AI service;
the bar sends the player's message through the job runner (the mock backend in-process, or
HTTPS to the Render backend), shows that the guest is thinking, and falls back to the script
with a notice when no usable reply comes; the settings choose the mode."""

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pygame
import pytest
from test_visit import S, click, make, new_visit, offline, pour  # noqa: F401 (fixture)

from bar_cadenza.ai import client
from bar_cadenza.ai.client import https_post, provider_for, transport
from bar_cadenza.ai.dialogue import DialogueReply, OrderProposal
from bar_cadenza.ai.jobs import JobRunner
from bar_cadenza.ai.mock import mock_backend
from bar_cadenza.app.main import load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.encounter import Line, Talk

E = pygame.event.Event
MS = 1_000_000


@pytest.fixture(scope="module")
def catalogue():
    return load_catalogue(resource_root())


def reply(text="I did, on weekends.", **fields) -> DialogueReply:
    return DialogueReply(
        utterance=text, expression_id=fields.pop("expression_id", "neutral"), intent="chat"
    ).model_copy(update=fields)


# --- the visit ---
def test_a_reply_is_the_guests_line_with_its_expression_and_facts(catalogue):
    v = new_visit(catalogue)  # Margot
    revision = v.say("Did you make that dress yourself?", 0, scripted=False)
    v.update(10 * S)
    assert v.lines[-1].speaker == "you" and v.encounter.talk is Talk.REQUEST_PENDING  # no script
    said = reply(expression_id="thoughtful", new_revelations=("margot_sews",))
    assert v.answer(revision, 10 * S, said)
    assert v.lines[-1] == Line("guest", "I did, on weekends.")
    assert v.expression == "thoughtful" and v.facts == ["margot_sews"]
    assert v.open_turn is not None  # she waits for the player's answer
    assert not v.answer(revision, 11 * S, said)  # once only
    assert v.lines[-1] == Line("guest", "I did, on weekends.") and len(v.lines) == 3


def test_a_failed_reply_is_answered_by_the_script(catalogue):
    v = new_visit(catalogue, lang="ko")
    revision = v.say("긴 하루였나요?", 0, scripted=False)
    assert v.answer(revision, S, None)
    assert v.lines[-1].text == v.script.before_serving[0].ko


def test_a_recommendation_pins_the_guests_choice_until_the_drink_starts(catalogue):
    v = new_visit(catalogue, glass=False)
    assert v.order.kind == "recommendation"
    choice = reply("A Gin Rickey sounds perfect.", intent="order")
    choice = choice.model_copy(update={"order_proposal": OrderProposal(recipe_id="gin_rickey")})
    assert v.answer(v.say("A Gin Rickey?", 0, scripted=False), S, choice)
    assert v.recipe_id == "gin_rickey"  # on the card
    assert v.order.kind == "recommendation" and v.order.recipe_id is None  # still scored so
    now = pour(v, "gin", 30_000, 2 * S)  # the drink is started
    other = choice.model_copy(update={"order_proposal": OrderProposal(recipe_id="margarita")})
    assert v.answer(v.say("Or a Margarita?", now, scripted=False), now + S, other)
    assert v.recipe_id == "gin_rickey" and v.lines[-1].speaker == "guest"

    named = new_visit(catalogue, shift=2, glass=False)  # Theo named his daiquiri
    assert named.answer(named.say("A Gin Rickey?", 0, scripted=False), S, choice)
    assert named.recipe_id == "daiquiri"


def test_the_guest_leaves_on_the_ais_cue_only_once_the_drink_is_finished(catalogue):
    v = new_visit(catalogue)
    make(v, "bees_knees")
    served = v.served_ns
    bye = reply("Well, I should go.", intent="finish_visit")
    assert v.answer(v.say("Another?", served + S, scripted=False), served + 2 * S, bye)
    assert not v.gone and v.lines[-1].text == "Well, I should go."  # still drinking (B021)
    finished = served + v.script.drink_ms * MS
    assert v.answer(v.say("Take care.", finished, scripted=False), finished + S, bye)
    assert v.gone and v.lines[-1].text == v.script.farewell.en  # the farewell stays scripted


# --- the bar ---
def wait_for(app, done, seconds=5.0) -> None:
    """Frames, in real time, until `done()` (the runner works on its own threads)."""
    end = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < end, "no reply in time"
        app.frame([], MS)
        time.sleep(0.005)


def open_bar(app, lang):
    click(app, "new_game")
    click(app, lang)
    click(app, "open")
    return app.scene


def send(app, message):
    app.frame([E(pygame.TEXTINPUT, text=message), E(pygame.KEYDOWN, key=pygame.K_RETURN, mod=0)], 0)


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_the_bar_talks_through_the_mock_backend(new_app, offline, lang):  # noqa: F811
    app = new_app
    gate = threading.Event()  # holds the reply back, to see the wait
    backend = mock_backend(app.catalogue)

    def post(body):
        gate.wait(5)
        return backend(body)

    app.runner = JobRunner(transport(post))
    try:
        bar = open_bar(app, lang)
        name = getattr(bar.visit.guest.name, lang)
        send(app, "긴 하루였나요?" if lang == "ko" else "Long day?")
        assert app.t("bar.thinking", name=name) in bar.status_lines(app.sim.sim_ns)
        app.frame([], 10 * S)  # no scripted reply while the AI's is on its way
        assert bar.visit.lines[-1].speaker == "you"
        gate.set()
        wait_for(app, lambda: bar.visit.lines[-1].speaker == "guest")
        assert bar.visit.lines[-1].text == getattr(bar.visit.script.before_serving[0], lang)
        assert bar.notice != "bar.ai_failed"
        assert app.t("bar.thinking", name=name) not in bar.status_lines(app.sim.sim_ns)
    finally:
        app.runner.shutdown()


def failing(job, cancel):
    raise OSError("the service is down")


def silent(job, cancel):
    cancel.wait(5)  # never answers in time


@pytest.mark.parametrize(
    ("provider", "timeout_s", "why"),
    [
        (failing, 5.0, "OSError"),
        (silent, 0.05, "timeout"),
        (transport(lambda body: (503, b'{"error": "PROVIDER_UNAVAILABLE"}')), 5.0, "PROVIDER"),
        (transport(lambda body: (200, b"<html>not the contract</html>")), 5.0, "INVALID_RESPONSE"),
    ],
)
def test_without_a_usable_reply_the_script_answers_with_a_notice(
    new_app, caplog, provider, timeout_s, why
):
    app = new_app
    app.runner = JobRunner(provider, timeout_s=timeout_s)
    try:
        bar = open_bar(app, "en")
        send(app, "My sister's secret wedding plans")
        wait_for(app, lambda: bar.visit.lines[-1].speaker == "guest")
        assert bar.visit.lines[-1].text == bar.visit.script.before_serving[0].en
        assert bar.notice == "bar.ai_failed"
        assert why in caplog.text and "secret wedding" not in caplog.text  # a code, no words
        assert bar.visit.encounter.can_send  # the player can talk on
    finally:
        app.runner.shutdown()


def test_a_late_reply_to_an_abandoned_visit_never_lands(new_app):
    app = new_app
    gate = threading.Event()
    backend = mock_backend(app.catalogue)
    app.runner = JobRunner(transport(lambda body: gate.wait(5) and backend(body)))
    try:
        bar = open_bar(app, "en")
        send(app, "Long day?")
        app.frame([E(pygame.KEYDOWN, key=pygame.K_ESCAPE, mod=0, unicode="", scancode=0)], 0)
        app.scene._apply(("modal", "menu"))  # leaves mid-visit: it starts over next time
        click(app, "continue")
        click(app, "open")
        again = app.scene
        assert again is not bar
        assert again.visit.encounter.encounter_id == bar.visit.encounter.encounter_id
        send(app, "Hello again")  # the same revision as the abandoned message
        gate.set()
        wait_for(app, lambda: again.visit.lines[-1].speaker == "guest")
        for _ in range(20):  # the abandoned reply would come about now
            app.frame([], MS)
            time.sleep(0.005)
        assert [line.speaker for line in again.visit.lines] == ["guest", "you", "guest"]
        assert again.notice != "bar.ai_failed"  # its own reply came from the backend
    finally:
        app.runner.shutdown()


def test_the_bar_says_when_live_dialogue_is_not_set_up(new_app):
    app = new_app
    app.ai_notice = "ai.not_configured"
    bar = open_bar(app, "ko")
    assert app.t("ai.not_configured") in bar.status_lines(app.sim.sim_ns)


# --- settings and transport ---
def test_the_mode_comes_from_the_settings(catalogue, monkeypatch):
    woke = []
    monkeypatch.setattr(client, "wake", woke.append)
    assert provider_for({}, catalogue) == (None, None)  # offline by default
    assert provider_for({"BAR_CADENZA_AI_MODE": "offline"}, catalogue) == (None, None)
    mock, notice = provider_for({"BAR_CADENZA_AI_MODE": "mock"}, catalogue)
    assert mock is not None and notice is None
    live = {"BAR_CADENZA_AI_MODE": "live", "BAR_CADENZA_AI_TOKEN": "t"}
    for env in (
        {"BAR_CADENZA_AI_MODE": "live"},
        live,  # no URL
        live | {"BAR_CADENZA_AI_URL": "http://bar-cadenza.example"},  # the token in the clear
        live | {"BAR_CADENZA_AI_URL": "https://x.onrender.com", "BAR_CADENZA_AI_TOKEN": " "},
        {"BAR_CADENZA_AI_MODE": "lvie"},
    ):
        assert provider_for(env, catalogue) == (None, "ai.not_configured"), env
    assert woke == []
    for url in ("https://x.onrender.com/", "http://127.0.0.1:8000"):
        provider, notice = provider_for(live | {"BAR_CADENZA_AI_URL": url}, catalogue)
        assert provider is not None and notice is None
    assert woke == ["https://x.onrender.com", "http://127.0.0.1:8000"]  # woken early


def test_the_https_post_sends_the_token_and_returns_any_answer():
    seen = []

    class Backend(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            seen.append((self.path, self.headers["Authorization"], body))
            ok = self.headers["Authorization"] == "Bearer right"
            self.send_response(200 if ok else 401)
            self.end_headers()
            self.wfile.write(b'{"ok": true}' if ok else b'{"error": "UNAUTHORIZED"}')

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Backend)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        assert https_post(url, "right", 5)(b"{}") == (200, b'{"ok": true}')
        assert https_post(url, "wrong", 5)(b"{}") == (401, b'{"error": "UNAUTHORIZED"}')
        assert seen[0] == ("/v1/dialogue", "Bearer right", b"{}")
    finally:
        server.shutdown()
        server.server_close()
    with pytest.raises(OSError):  # nobody there: the job reports it, the script answers
        https_post(url, "right", 5)(b"{}")
