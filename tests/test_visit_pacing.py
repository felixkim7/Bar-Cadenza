"""T022 (B021): visits end naturally. Served, the guest drinks over the script's time, the
glass emptying a sip at a time, and never leaves before finishing; then at a pause in the
talk, as the reply once the lines after serving have run out, or with the reply to the third
message after finishing. Lines that run out while she drinks are answered with a lingering
line. Discard remarks are capped per visit, and nudges apart (T033C). Once the guest has gone nothing
happens: a late reply is dropped, nothing can be said, served or thrown out, and the visit
is saved once. A long visit (Margot, shift 1) and a short one (Theo, shift 2)."""

import pygame
import pytest
from conftest import glass_on
from test_visit import E, S, click, make, new_visit, pour, send, talk

from bar_cadenza.app.main import load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.encounter import InvalidTransition, Outcome, Talk, VisitRecord
from bar_cadenza.domain.session import Session
from bar_cadenza.scenes.shell import Bar

MS = 1_000_000


@pytest.fixture(scope="module")
def catalogue():
    return load_catalogue(resource_root())


def serve(v, now=0) -> int:
    """Make the drink she asked for (her named one, or a Bee's Knees) and serve it; returns
    when it was served."""
    assert make(v, v.order.recipe_id or "bees_knees", now) is Outcome.PLEASED
    return v.served_ns


def test_the_long_visit_ends_at_a_pause_once_her_drink_is_finished(catalogue):
    v = new_visit(catalogue)
    served = serve(v)
    drink, pause = v.script.drink_ms * MS, catalogue.balance.closing_pause_ms * MS
    assert v.script.drink_ms == 240_000  # four minutes of game time
    eighths = [v.drink_left(served + k * drink // 8) for k in (0, 1, 4, 7, 8, 9)]
    assert eighths == [1, 0.875, 0.5, 0.125, 0, 0] and v.drink_left(served + 1) == 1

    now = served
    for line in v.script.after_serving:  # the talk goes on
        now += 20 * S
        assert talk(v, now) == line.en
    assert talk(v, now + 20 * S) == v.script.lingering.en  # her lines are out, her drink not
    v.update(served + drink - 1)  # a long silence while she drinks: she stays
    assert not v.gone and not v.finished(served + drink - 1)
    v.update(served + drink + pause - 1)  # the pause counts from the last sip
    assert not v.gone
    v.update(served + drink + pause)
    assert v.gone and v.lines[-1].text == v.script.farewell.en
    assert v.glass_id and not v.tidy  # her empty glass stays until the bar is cleared
    assert v.clear_bar(served + drink + pause) and v.glass_id is None and v.tidy
    record = VisitRecord(
        "shift1-margot_hale",
        1,
        "margot_hale",
        "bees_knees",
        Outcome.PLEASED,
        tuple(v.lines),
        tuple(v.facts),
        v.order.revealed,
        fact_lines=tuple(v.fact_lines.items()),  # T027
    )
    assert v.record == record
    # T023: what she told is kept: her savings, said after serving
    assert v.record.facts == ("margot_studio",)  # served before any talk


def test_the_short_visit_ends_with_his_reply_once_his_lines_have_run_out(catalogue):
    v = new_visit(catalogue, seat=1)
    assert v.guest.character_id == "theo_park" and v.order.recipe_id == "daiquiri"
    assert v.script.drink_ms == 90_000
    served = serve(v)
    assert talk(v, served + S) == v.script.after_serving[0].en
    assert talk(v, served + 10 * S) == v.script.lingering.en  # serving does not end the visit
    finished = served + v.script.drink_ms * MS
    assert not v.gone
    assert talk(v, finished) == v.script.farewell.en and v.gone
    assert v.encounter.talk is Talk.CLOSED


def test_once_finished_she_leaves_with_the_reply_to_the_third_message(catalogue):
    v = new_visit(catalogue)
    finished = serve(v) + v.script.drink_ms * MS
    cap = catalogue.balance.closing_exchanges
    assert len(v.script.after_serving) > cap  # her lines would last longer
    replies = [talk(v, finished + k * 3 * S) for k in range(cap)]  # no pause between
    assert replies[:-1] == [line.en for line in v.script.after_serving[: cap - 1]]
    assert replies[-1] == v.script.farewell.en and v.gone


def test_discard_remarks_are_capped_per_visit_and_the_nudge_apart(catalogue):
    v = new_visit(catalogue)
    cap, now = catalogue.balance.max_unprompted, 0
    for _ in range(cap + 1):
        now = pour(v, "gin", 15_000, now)
        assert v.discard(now)
    said = [v.script.discarded.en, *(x.en for x in v.guest.variants["discarded"])]
    remarks = [line.text for line in v.lines if line.text in said]
    assert remarks == said[:cap]  # in turn (T033C); the last one thrown out without a word
    now += catalogue.balance.reply_grace_ms * MS
    v.update(now)  # a silence past the grace: her one nudge, capped apart (T033C, D057)
    assert v.open_turn.nudged and v.lines[-1].text == v.script.nudge.en
    serve(v, now)  # her reaction and farewell are not remarks: still said
    assert v.lines[-1].text == v.script.reactions.pleased.en
    v.leave()
    assert v.lines[-1].text == v.script.farewell.en


def test_once_she_has_gone_nothing_happens(catalogue):
    v = new_visit(catalogue)
    served = serve(v)
    v.say("One more thing—", served + S)
    revision = v.encounter.revision
    record = v.leave()  # the bar closes before her reply, her drink half drunk
    assert v.glass_id  # served: the glass stays on the counter until it is cleared
    lines = list(v.lines)
    v.update(served + 20 * 60 * S)  # her reply would be due, then a long silence
    assert v.lines == lines and lines[-1].text == v.script.farewell.en  # no reply, no nudge
    assert not v.encounter.receive_reply(revision)  # a late callback is dropped
    assert v.encounter.talk is Talk.CLOSED and not v.encounter.can_send
    later = served + 21 * 60 * S
    for act in (lambda: v.say("Hello?", later), lambda: v.serve(later), lambda: v.discard(later)):
        with pytest.raises(InvalidTransition):
            act()
    assert v.leave() == record and v.lines == lines  # leaving again says nothing


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_in_the_bar_his_glass_empties_and_the_visit_ends_once(new_app, monkeypatch, lang):
    app = new_app
    # Theo the night's last guest (T033): Margot and Finn seen to
    app.session = Session(lang, 1, visited={"shift1-margot_hale", "shift1-finn_dune"})
    app.go(Bar(app))
    app.frame([], 0)
    bar, saved = app.scene, []
    v, finish = bar.visit, app.finish_visit
    monkeypatch.setattr(
        app, "finish_visit", lambda record, *rest: saved.append(record) or finish(record, *rest)
    )
    assert v.guest.character_id == "theo_park"
    glass_on(v)
    serve(v, app.sim.sim_ns)
    while app.sim.sim_ns < v.served_ns:  # the clock catches up with the drink's last step
        app.frame([], min(S, v.served_ns - app.sim.sim_ns))
    full, drink = v.vessels["glass"].total_ul, v.script.drink_ms * MS
    assert bar.shown_ul("glass", app.sim.sim_ns) == full

    send(app, "Congratulations!")
    assert v.lines[-1].text == getattr(v.script.after_serving[0], lang)
    send(app, "What's next for you?")
    assert v.lines[-1].text == getattr(v.script.lingering, lang)
    while app.sim.sim_ns < v.served_ns + drink // 2:
        app.frame([], S)
    assert bar.shown_ul("glass", app.sim.sim_ns) == round(full / 2)  # half drunk
    while bar.here:
        app.frame([], S)
    pause = app.catalogue.balance.closing_pause_ms * MS
    assert app.sim.sim_ns == v.served_ns + drink + pause  # gone at the pause after the last sip
    assert v.lines[-1].text == getattr(v.script.farewell, lang) and v.glass_id  # it stays
    assert bar.notice == "bar.last_guest" and bar.save_notice == "save.done"

    app.frame([E(pygame.TEXTINPUT, text="Wait!"), E(pygame.KEYDOWN, key=pygame.K_RETURN, mod=0)], S)
    click(app, "shaker")  # Serve is Clear the bar once served (2026-12-07)
    for _ in range(30):
        app.frame([], S)
    assert bar.notice == "bar.last_guest" and v.lines[-1].text == getattr(v.script.farewell, lang)
    assert saved == [
        VisitRecord(
            "shift1-theo_park",
            1,
            "theo_park",
            "daiquiri",
            Outcome.PLEASED,
            tuple(v.lines),
            (),
            v.script.revealed,
        )
    ]  # served at once: none of his lines that tell about him were said
