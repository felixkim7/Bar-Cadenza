"""T025 and T026 on the game's side (D036, D038): the visit applies a validated reply from
the AI service; the bar sends the player's message through the job runner (the mock backend
in-process, or HTTPS to the Render backend) and shows that the guest is thinking. When no
usable reply comes, the guest waits while the player chooses Retry (the same request), the
script or playing offline; a lasting failure turns live dialogue off. The settings choose the
mode; a pasted playtest code is checked and kept; the backend is checked while it wakes."""

import json
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pygame
import pytest
from test_visit import S, click, make, new_visit, offline, pour  # noqa: F401 (fixture)

from bar_cadenza.ai import client
from bar_cadenza.ai.client import check_code, https_post, provider_for, reason, transport
from bar_cadenza.ai.dialogue import DialogueReply, OrderProposal
from bar_cadenza.ai.jobs import JobRunner
from bar_cadenza.ai.mock import mock_backend
from bar_cadenza.app.main import load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.encounter import Line, Talk
from bar_cadenza.scenes import shell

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


def test_a_recommendation_the_guest_settles_on_is_never_pinned(catalogue):
    v = new_visit(catalogue, glass=False)
    assert v.order.kind == "recommendation"
    choice = reply("A Gin Rickey sounds perfect.", intent="order")
    choice = choice.model_copy(update={"order_proposal": OrderProposal(recipe_id="gin_rickey")})
    assert v.answer(v.say("A Gin Rickey?", 0, scripted=False), S, choice)
    assert v.recipe_id is None  # only the player pins (D057)
    assert v.order.kind == "recommendation" and v.order.recipe_id is None  # scored so
    now = pour(v, "gin", 30_000, 2 * S)  # the drink is started
    other = choice.model_copy(update={"order_proposal": OrderProposal(recipe_id="margarita")})
    assert v.answer(v.say("Or a Margarita?", now, scripted=False), now + S, other)
    assert v.recipe_id is None and v.lines[-1].speaker == "guest"

    named = new_visit(catalogue, seat=1, glass=False)  # Theo named his daiquiri, then agrees
    assert named.answer(named.say("A Gin Rickey?", 0, scripted=False), S, choice)
    assert named.order.recipe_id == "gin_rickey" and named.recipe_id is None  # D055, D057
    assert named.order.kind == "named"


def test_the_guest_leaves_on_the_ais_cue_only_once_the_drink_is_finished(catalogue):
    v = new_visit(catalogue)
    make(v, "bees_knees")
    served = v.served_ns
    bye = reply("Well, I should go.", intent="finish_visit")
    assert v.answer(v.say("Another?", served + S, scripted=False), served + 2 * S, bye)
    assert not v.gone and v.lines[-1].text == "Well, I should go."  # still drinking (B021)
    finished = served + v.script.drink_ms * MS
    bye = reply("Good night, and thanks.", intent="finish_visit")
    assert v.answer(v.say("Take care.", finished, scripted=False), finished + S, bye)
    assert v.gone and v.lines[-1].text == "Good night, and thanks."  # the goodbye (T033C)
    assert v.script.farewell.en not in [line.text for line in v.lines]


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


def choose(app, action):
    """Click one of the plates shown after a failed reply (T026)."""
    pos = app.scene.choice_rects()[action].center
    app.frame(
        [E(pygame.MOUSEBUTTONDOWN, pos=pos, button=1), E(pygame.MOUSEBUTTONUP, pos=pos, button=1)],
        0,
    )


def answering(status, code):
    return transport(lambda body: (status, json.dumps({"error": code}).encode()))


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
        assert bar.failed is None and app.ai_state == "ready"
        assert app.t("bar.thinking", name=name) not in bar.status_lines(app.sim.sim_ns)
    finally:
        app.runner.shutdown()


def failing(job, cancel):
    raise OSError("the service is down")


def silent(job, cancel):
    cancel.wait(5)  # never answers in time


@pytest.mark.parametrize(
    ("provider", "timeout_s", "why", "logged"),
    [
        (failing, 5.0, "network", "OSError"),
        (silent, 0.05, "timeout", "timeout"),
        (answering(503, "PROVIDER_UNAVAILABLE"), 5.0, "PROVIDER_UNAVAILABLE", "PROVIDER"),
        (answering(429, "RATE_LIMITED"), 5.0, "RATE_LIMITED", "RATE_LIMITED"),
        (transport(lambda body: (200, b"<html>no</html>")), 5.0, "INVALID_RESPONSE", "INVALID"),
    ],
)
def test_without_a_usable_reply_the_guest_waits_for_the_players_choice(
    new_app, caplog, provider, timeout_s, why, logged
):
    app = new_app
    app.runner = JobRunner(provider, timeout_s=timeout_s)
    try:
        bar = open_bar(app, "en")
        send(app, "My sister's secret wedding plans")
        wait_for(app, lambda: bar.failed is not None)
        assert bar.failed[2] == why  # its notice, drawn in the conversation (bar.ai_failed.*)
        for _ in range(5):  # time goes on; no line meanwhile
            app.frame([], S)
        assert bar.visit.lines[-1].speaker == "you" and not bar.visit.encounter.can_send
        assert set(bar.choice_rects()) == {"retry", "script", "offline"}
        assert logged in caplog.text and "secret wedding" not in caplog.text  # a code, no words
        choose(app, "script")
        assert bar.visit.lines[-1].text == bar.visit.script.before_serving[0].en
        assert bar.failed is None and bar.visit.encounter.can_send and app.runner is not None
    finally:
        app.runner.shutdown()


def test_retry_sends_the_same_request_and_the_late_first_reply_never_lands(new_app):
    app = new_app
    backend, sent, first, clock = mock_backend(app.catalogue), [], threading.Event(), [0.0]
    posted = threading.Event()

    def post(body):
        sent.append(body)
        if len(sent) == 1:
            posted.set()
            first.wait(5)  # this one answers only after the runner has given up on it
        return backend(body)

    app.runner = JobRunner(transport(post), timeout_s=1.0, clock=lambda: clock[0])
    try:
        bar = open_bar(app, "en")
        send(app, "Long day?")
        # Out before the runner gives up on it: otherwise it is dropped unsent and the
        # retry would be the first post.
        assert posted.wait(5)
        clock[0] = 2.0  # past the timeout
        wait_for(app, lambda: bar.failed is not None)
        assert bar.failed[2] == "timeout"
        choose(app, "retry")
        assert bar.failed is None
        wait_for(app, lambda: bar.visit.lines[-1].speaker == "guest")
        first.set()  # the first reply arrives late
        for _ in range(20):
            app.frame([], MS)
            time.sleep(0.005)
        assert [line.speaker for line in bar.visit.lines] == ["guest", "you", "guest"]
        assert len(sent) == 2 and sent[0] == sent[1]  # the backend can give back its reply
        assert app.runner.stats["timeout"] == app.runner.stats["ok"] == 1  # the late one dropped
    finally:
        app.runner.shutdown()


@pytest.mark.parametrize(
    ("status", "code"),
    [(402, "BUDGET_EXHAUSTED"), (401, "UNAUTHORIZED"), (409, "CONTENT_VERSION_MISMATCH")],
)
@pytest.mark.usefixtures("offline")
def test_a_lasting_failure_turns_live_dialogue_off_and_the_visit_goes_on(new_app, status, code):
    app, calls = new_app, []
    answer = answering(status, code)
    runner = app.runner = JobRunner(lambda job, cancel: calls.append(job) or answer(job, cancel))
    bar = open_bar(app, "ko")
    send(app, "긴 하루였나요?")
    wait_for(app, lambda: bar.visit.lines[-1].speaker == "guest")  # no choice: the script
    assert bar.visit.lines[-1].text == bar.visit.script.before_serving[0].ko
    assert app.runner is None and bar.failed is None
    assert app.t(f"ai.off.{code}") in bar.status_lines(app.sim.sim_ns)
    assert not any(t.is_alive() for t in runner._threads)  # its workers stopped
    send(app, "또 오셨네요")
    app.frame([], S)  # offline now: the script answers, nothing is sent
    app.frame([], S)
    assert bar.visit.lines[-1].text == bar.visit.script.before_serving[1].ko and len(calls) == 1


def test_a_request_that_would_fail_again_is_answered_by_the_script(new_app):
    app = new_app
    app.runner = JobRunner(answering(400, "INVALID_CONTEXT"))
    try:
        bar = open_bar(app, "en")
        send(app, "Long day?")
        wait_for(app, lambda: bar.visit.lines[-1].speaker == "guest")
        assert bar.failed is None and bar.notice == "bar.ai_failed.INVALID_CONTEXT"
        assert app.runner is not None  # live dialogue stays on for the next message
    finally:
        app.runner.shutdown()


@pytest.mark.usefixtures("offline")
def test_play_offline_lets_the_visit_go_on_from_the_scripts(new_app):
    app = new_app
    runner = app.runner = JobRunner(failing)
    bar = open_bar(app, "en")
    send(app, "Long day?")
    wait_for(app, lambda: bar.failed is not None)
    choose(app, "offline")
    assert app.runner is None and bar.notice == "ai.offline"
    assert not any(t.is_alive() for t in runner._threads)
    assert bar.visit.lines[-1].text == bar.visit.script.before_serving[0].en
    send(app, "Tell me more")
    app.frame([], S)
    app.frame([], S)
    assert bar.visit.lines[-1].text == bar.visit.script.before_serving[1].en


def test_the_bar_says_while_the_ai_service_is_waking(new_app):
    app = new_app
    app.runner = JobRunner(transport(mock_backend(app.catalogue)))
    try:
        app.ai_state = "connecting"
        bar = open_bar(app, "en")
        assert app.t("ai.connecting") in bar.status_lines(app.sim.sim_ns)
        app.ai_state = "unreachable"
        assert app.t("ai.unreachable") in bar.status_lines(app.sim.sim_ns)
        app.ai_state = "ready"
        assert not {app.t("ai.connecting"), app.t("ai.unreachable")} & set(
            bar.status_lines(app.sim.sim_ns)
        )
    finally:
        app.runner.shutdown()


def test_reconnecting_or_going_offline_stops_the_workers(new_app):
    app = new_app
    app.connect({"BAR_CADENZA_AI_MODE": "mock"})
    first = app.runner
    app.connect({"BAR_CADENZA_AI_MODE": "mock"})
    second = app.runner
    assert second is not first and not any(t.is_alive() for t in first._threads)
    app.go_offline()
    assert app.runner is None and not any(t.is_alive() for t in second._threads)


def test_failures_are_named_for_their_notices():
    assert reason("timeout") == "timeout" and reason("busy") == "busy"
    assert reason("TimeoutError: The read operation timed out") == "timeout"
    assert reason("BUDGET_EXHAUSTED") == "BUDGET_EXHAUSTED"
    assert reason("URLError: <urlopen error [Errno 11001]>") == "network"
    assert reason("RemoteDisconnected: closed") == "network"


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
        assert again.failed is None  # its own reply came from the backend
    finally:
        app.runner.shutdown()


def test_the_bar_says_when_live_dialogue_is_not_set_up(new_app):
    app = new_app
    app.ai_notice = "ai.not_configured"
    bar = open_bar(app, "ko")
    assert app.t("ai.not_configured") in bar.status_lines(app.sim.sim_ns)


# --- settings and transport ---
def test_the_mode_comes_from_the_settings(catalogue, monkeypatch, saved_codes):
    woke = []
    monkeypatch.setattr(client, "wake", lambda url, report: woke.append(url))
    assert provider_for({}, catalogue) == (None, None)  # offline by default
    assert provider_for({"BAR_CADENZA_AI_MODE": "offline"}, catalogue) == (None, None)
    mock, notice = provider_for({"BAR_CADENZA_AI_MODE": "mock"}, catalogue)
    assert mock is not None and notice is None
    live = {"BAR_CADENZA_AI_MODE": "live", "BAR_CADENZA_AI_TOKEN": "t"}
    for env in (
        {"BAR_CADENZA_AI_MODE": "live"},
        live,  # no URL
        live | {"BAR_CADENZA_AI_URL": "http://bar-cadenza.example"},  # the token in the clear
        {"BAR_CADENZA_AI_MODE": "lvie"},
    ):
        assert provider_for(env, catalogue) == (None, "ai.not_configured"), env
    no_token = live | {"BAR_CADENZA_AI_URL": "https://x.onrender.com", "BAR_CADENZA_AI_TOKEN": " "}
    assert provider_for(no_token, catalogue) == (None, "ai.no_code")  # no code saved either
    assert woke == []
    for url in ("https://x.onrender.com/", "http://127.0.0.1:8000"):
        provider, notice = provider_for(live | {"BAR_CADENZA_AI_URL": url}, catalogue)
        assert provider is not None and notice is None
    saved_codes.append("ABCD-EFGH")  # a pasted playtest code stands in for the token
    provider, notice = provider_for(no_token, catalogue)
    assert provider is not None and notice is None
    assert woke == ["https://x.onrender.com", "http://127.0.0.1:8000", "https://x.onrender.com"]


@contextmanager
def backend_at(answer):
    """A local HTTP server: `answer(method, path, authorization)` gives (status, body)."""

    class Backend(BaseHTTPRequestHandler):
        def _reply(self, method):
            if method == "POST":
                self.rfile.read(int(self.headers["Content-Length"]))
            status, body = answer(method, self.path, self.headers["Authorization"])
            self.send_response(status)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._reply("GET")

        def do_POST(self):
            self._reply("POST")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Backend)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


def test_a_playtest_code_is_checked_with_the_backend():
    def answer(method, path, authorization):
        ok = path == "/v1/auth" and authorization == "Bearer GOOD-CODE"
        return (200, b'{"ok": true}') if ok else (401, b'{"error": "UNAUTHORIZED"}')

    with backend_at(answer) as url:
        assert check_code(url, " GOOD-CODE\n") == "ok"
        assert check_code(url, "WRONG") == "rejected"
    assert check_code(url, "GOOD-CODE") == "unreachable"  # nobody there now


def test_waking_reports_connecting_then_ready_or_unreachable(monkeypatch):
    monkeypatch.setattr(client, "READY_POLL_S", 0.01)
    answers = [503, 503, 200]  # not ready twice, then ready

    def answer(method, path, authorization):
        return answers.pop(0) if path == "/readyz" else 404, b"{}"

    def states_of(url):
        states, done = [], threading.Event()

        def report(state):
            states.append(state)
            if state != "connecting":
                done.set()

        client.wake(url, report)
        assert done.wait(5)
        return states

    with backend_at(answer) as url:
        assert states_of(url) == ["connecting", "ready"] and answers == []
    monkeypatch.setattr(client, "LIVE_TIMEOUT_S", 0.3)
    assert states_of(url) == ["connecting", "unreachable"]  # nobody there


def test_a_pasted_playtest_code_is_checked_saved_and_turns_live_dialogue_on(
    new_app, monkeypatch, saved_codes
):
    app, checked, connected, clipboard = new_app, [], [], [""]
    app.code_wanted, app.ai_url = True, "https://x.onrender.com"
    app.scene = shell.MainMenu(app)

    def check(url, code):
        checked.append((url, code))
        return "ok" if code == "GOOD-CODE" else "rejected"

    monkeypatch.setattr(shell, "check_code", check)
    monkeypatch.setattr(app, "connect", lambda: connected.append(True))
    monkeypatch.setattr(pygame.scrap, "get_text", lambda: clipboard[0])
    click(app, "playtest_code")  # nothing copied
    assert app.scene.notice == "menu.code_empty" and checked == []
    clipboard[0] = " WRONG "
    click(app, "playtest_code")
    wait_for(app, lambda: app.scene.notice != "menu.code_checking")
    assert app.scene.notice == "menu.code_rejected" and saved_codes == [] and connected == []
    clipboard[0] = "GOOD-CODE\n"
    click(app, "playtest_code")
    wait_for(app, lambda: app.scene.notice != "menu.code_checking")
    assert app.scene.notice == "menu.code_ok" and saved_codes == ["GOOD-CODE"] and connected
    assert checked == [(app.ai_url, "WRONG"), (app.ai_url, "GOOD-CODE")]
    app.code_wanted = False
    assert "playtest_code" not in [a for a, _ in shell.MainMenu(app).buttons.items]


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
