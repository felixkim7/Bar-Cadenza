"""T021 (B020): the conversation goes on while the player's hands are busy. Sending is never
blocked: a message goes mid-shake, the guest's reply arrives mid-shake and is answered
afterwards, the draft and an IME composition kept. The guest's wait for a reply counts only
free hands and an empty chat field, never busy time, typing or the guest's own thinking;
after the reply grace the guest nudges, once a visit since T033C (D057), and after their
reply a quiet spell brings a question of their own. Lines said while the conversation is
folded or scrolled back stay unread until shown. Time goes on through typing and waiting."""

import math

import pygame
import pytest
from test_bar_views import open_bar, tap
from test_visit import E, S, click, new_visit, pour_in_game, send

from bar_cadenza.app.main import load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.encounter import Talk
from bar_cadenza.scenes.shell import CHAT_ROWS, TRANSCRIPT_RECT, WHISKEY_SOUR
from bar_cadenza.systems.shaking import CAP_NS, STRAINER_NS
from bar_cadenza.systems.visit import REPLY_DELAY_NS, Line

MS = 1_000_000


@pytest.fixture(scope="module")
def catalogue():
    return load_catalogue(resource_root())


def hold_pour(v, now, seconds) -> int:
    """Hold a pour of gin into the jigger for `seconds`, updating once a second; returns the
    time after."""
    v.pick_bottle("gin")
    v.aim("jigger", now)
    v.start_pour(now)
    for _ in range(seconds):
        now += S
        v.update(now)
    v.end_pour(now)
    v.finish_pour(now)
    return now


def test_the_guest_waits_only_while_the_player_is_idle(catalogue):
    v = new_visit(catalogue)
    turn = v.open_turn  # her order waits for a reply
    assert turn.said_ns == 0 and turn.read_ns is None and v.unread == 1
    v.update(0)
    assert turn.read_ns == 0 and v.unread == 0
    v.update(5 * S)  # idle
    v.update(8 * S, typing=True)  # an answer being typed: not silence
    assert turn.started_ns == 8 * S and turn.silent_ns == 5 * S
    now = hold_pour(v, 8 * S, 4)  # hands busy: not silence either
    assert (turn.silent_ns, turn.busy_ns) == (5 * S, 4 * S)
    v.say("Coming right up.", now)
    assert turn.answered_ns == now and v.open_turn is None
    v.update(now + REPLY_DELAY_NS - MS)  # she is thinking: nobody waits on the player
    assert v.open_turn is None
    v.update(now + REPLY_DELAY_NS)
    assert v.open_turn.said_ns == now + REPLY_DELAY_NS and v.open_turn.silent_ns == 0
    assert len(v.encounter.turns) == 2


def test_the_guest_nudges_once_a_visit_after_the_reply_grace(catalogue):
    v = new_visit(catalogue)
    grace, nudge = catalogue.balance.reply_grace_ms * MS, v.script.nudge.en

    def nudges():
        return sum(line.text == nudge for line in v.lines)

    v.update(grace - MS)
    assert nudges() == 0
    now = hold_pour(v, grace - MS, 60)  # a minute's pour does not count
    v.update(now + 60 * S, typing=True)  # nor a minute's typing
    assert nudges() == 0 and v.open_turn.busy_ns == 60 * S
    v.update(now + 60 * S + MS)  # the last millisecond of silence
    assert nudges() == 1 and v.lines[-1] == Line("guest", nudge) and v.open_turn.nudged
    v.update(now + 20 * 60 * S)  # once per silence
    assert nudges() == 1 and len(v.encounter.turns) == 1  # the same wait goes on
    now += 20 * 60 * S
    v.say("Sorry, long night.", now)
    now += REPLY_DELAY_NS
    v.update(now)  # her reply: a new wait
    v.update(now + grace)
    assert nudges() == 1  # one a visit (T033C, D057)


def test_lines_said_out_of_sight_stay_unread_until_shown(catalogue):
    v = new_visit(catalogue)
    v.update(0)
    v.say("Long day?", 0)
    v.update(REPLY_DELAY_NS, seeing=False)  # the conversation folded or scrolled back
    assert v.unread == 1 and v.encounter.talk is Talk.RESPONSE_AVAILABLE
    assert v.open_turn.read_ns is None and v.encounter.can_send  # she can be answered unread
    v.update(REPLY_DELAY_NS + S)
    assert v.unread == 0 and v.encounter.talk is Talk.AWAITING_PLAYER
    assert v.open_turn.read_ns == REPLY_DELAY_NS + S


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_talk_goes_on_through_a_shake(new_app, lang):
    """M2: a message sent mid-shake, the reply arriving mid-shake, answered afterwards; the
    draft and its composition kept; time going on through typing and the wait."""
    app = new_app
    bar = open_bar(app, lang)
    v = bar.visit
    pour_in_game(app, "gin", 2)
    click(app, "shaker")  # closed: its strainer, then its cap
    app.frame([], STRAINER_NS + CAP_NS)
    center = bar.mix_rect.center

    def strokes(first, last):
        for k in range(first, last):
            y = center[1] + round(50 * math.sin(2 * math.pi * 3 * k / 60))
            app.frame([E(pygame.MOUSEMOTION, pos=(center[0], y))], S // 60)

    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=center, button=1)], 0)
    strokes(1, 31)
    said = len(v.lines)
    app.frame(
        [E(pygame.TEXTINPUT, text="Long day?"), E(pygame.KEYDOWN, key=pygame.K_RETURN, mod=0)], 0
    )
    assert v.shake and v.lines[said] == Line("you", "Long day?")  # never blocked
    app.frame([E(pygame.TEXTINPUT, text="I hear you. ")], 0)  # the next answer, begun
    app.frame([E(pygame.TEXTEDITING, text="ㅎ", start=1, length=0)], 0)  # composing
    strokes(31, 181)  # 2.5 s more: her reply comes while the shaker goes on
    assert v.shake and v.lines[-1].speaker == "guest" and len(v.lines) == said + 2
    app.frame([E(pygame.MOUSEBUTTONUP, pos=center, button=1)], 0)
    assert bar.field.text == "I hear you. " and bar.field.composition == "ㅎ"
    turn = v.open_turn  # her reply's wait: the shake was busy, the draft an answer coming
    assert turn.busy_ns > 0 and turn.silent_ns == 0 and turn.started_ns - turn.said_ns <= S // 60

    start = app.sim.sim_ns
    app.frame([E(pygame.TEXTINPUT, text="흠")], 0)
    for _ in range(40):  # 40 s of typing: time goes on, and it is not silence
        app.frame([E(pygame.TEXTINPUT, text=".")], S)
    assert app.sim.sim_ns == start + 40 * S and turn.silent_ns == 0
    app.frame([E(pygame.KEYDOWN, key=pygame.K_RETURN, mod=0)], 0)
    assert v.lines[-1] == Line("you", "I hear you. 흠" + "." * 40) and turn.answered_ns
    grace = app.catalogue.balance.reply_grace_ms * MS
    for _ in range(round((REPLY_DELAY_NS + grace) / S) + 1):  # her reply, then a silence:
        app.frame([], S)  # 15 s of it bring a question of her own (T033C), not yet a nudge
    assert v.lines[-1].text == getattr(v.guest.questions["stranger"][0], lang)


def wheel(app, notches):
    app.frame([E(pygame.MOUSEMOTION, pos=TRANSCRIPT_RECT.center)], 0)
    app.frame([E(pygame.MOUSEWHEEL, x=0, y=notches, flipped=False)], 0)


def test_unread_lines_wait_for_the_player_folded_or_scrolled_back(new_app):
    app = new_app
    bar = open_bar(app)
    v = bar.visit
    tap(app, bar.arrow_rect("transcript").center)  # fold the conversation
    send(app, "Long day?")
    assert v.unread == 1 and v.encounter.talk is Talk.RESPONSE_AVAILABLE
    bar.draw(app.screen)  # a badge under the tab's arrow
    x, y = bar.transcript_rect().centerx, bar.arrow_rect("transcript").bottom + 20
    assert app.screen.get_at((x - 9, y))[:3] == WHISKEY_SOUR
    tap(app, bar.arrow_rect("transcript").center)  # unfolded: read
    assert v.unread == 0 and v.encounter.talk is Talk.AWAITING_PLAYER

    for message in ("Really?", "Tell me more.", "And then?"):
        send(app, message)
    wheel(app, 2)
    assert bar.chat_scroll == 2 * CHAT_ROWS and "chat:latest" in bar.router.holds
    scrolled = bar.chat_scroll
    send(app, "Go on.")  # her reply arrives while scrolled back
    assert v.unread == 1 and bar.chat_scroll > scrolled  # what was in view stays put
    tap(app, bar.latest_rect().center)  # back to the newest: read
    assert bar.chat_scroll == 0 and v.unread == 0 and "chat:latest" not in bar.router.holds
    wheel(app, -1)  # nothing below the newest
    assert bar.chat_scroll == 0
