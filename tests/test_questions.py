"""T033C round 3 (D057): the guest's questions and nudges, offline. After the guest's reply
to the player, 15 s of quiet brings a question of their own for the bartender, by the
relationship stage and at most their curiosity a visit (each once, a return starting further
on); a line left unanswered for 30 s brings the script's nudge, once a visit. Below level 8
only time with free hands counts; from level 8 they come during a held shake too."""

import dataclasses

import pytest
from test_visit import click, offline, pour, send  # noqa: F401 (offline: a fixture)

from bar_cadenza.app.main import load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.encounter import Line, Outcome, VisitRecord
from bar_cadenza.systems import progression
from bar_cadenza.systems.progression import Progress, Unlocks
from bar_cadenza.systems.shaking import CAP_NS, STRAINER_NS
from bar_cadenza.systems.visit import REPLY_DELAY_NS, Visit

S = 1_000_000_000


@pytest.fixture(scope="module")
def catalogue():
    return load_catalogue(resource_root())


def new(catalogue, guest="margot_hale", level=3, stage="stranger", script=None, before=0, heard=()):
    """The guest's visit at the player's `level` and `stage`, after `before` earlier ones (the
    first of them with the guest's lines `heard`); their greeting said at 0."""
    earlier = [
        VisitRecord(
            f"shift{n}-{guest}",
            n,
            guest,
            None,
            Outcome.PLEASED,
            tuple(Line("guest", text) for text in heard) if n == 1 else (),
        )  # fmt: skip
        for n in range(1, before + 1)
    ]
    script = catalogue.visits[script or f"{guest}_first_visit"]
    progress = Progress(Unlocks(catalogue), level)
    return Visit(catalogue, script, before + 1, "en", 0, earlier, progress=progress, stage=stage)


def asked(catalogue, guest, stage, *indexes):
    return [catalogue.characters[guest].questions[stage][i].en for i in indexes]


def exchange(v, now) -> int:
    """The player answers at `now`; returns when the guest's reply has come."""
    v.say("Mm.", now)
    v.update(now + REPLY_DELAY_NS)
    return now + REPLY_DELAY_NS


def said(v) -> list[str]:
    return [line.text for line in v.lines if line.speaker == "guest"]


def test_a_quiet_spell_after_her_reply_brings_her_questions_and_one_nudge_a_visit(catalogue):
    v = new(catalogue)
    nudge = v.script.nudge.en
    v.update(20 * S)  # her order unanswered: a nudge comes at 30 s, never a question
    assert len(said(v)) == 1
    v.update(30 * S)
    assert said(v)[-1] == nudge
    t = exchange(v, 32 * S)  # her reply
    v.update(t + 14 * S)
    assert len(said(v)) == 3
    v.update(t + 15 * S)
    assert said(v)[-1] == asked(catalogue, "margot_hale", "stranger", 0)[0]
    reply_wait, question_wait = v.encounter.turns[-2:]
    assert reply_wait.reply and reply_wait.ended_ns == t + 15 * S  # let go for the question
    assert not question_wait.reply and v.open_turn is question_wait
    v.update(t + 60 * S)  # her question unanswered: no second nudge
    assert len(said(v)) == 4
    t = exchange(v, t + 61 * S)
    v.update(t + 15 * S)
    assert said(v)[-1] == asked(catalogue, "margot_hale", "stranger", 1)[0]
    t = exchange(v, t + 16 * S)
    v.update(t + 60 * S)  # her curiosity is 2: no third
    assert len(said(v)) == 7


def test_busy_hands_hold_them_off_at_beginner_levels_only(catalogue):
    first = asked(catalogue, "margot_hale", "stranger", 0)[0]
    for level, question in ((3, False), (9, True)):
        v = new(catalogue, level=level)
        t = exchange(v, 0)
        t = pour(v, "gin", 30_000, t)
        assert v.close_shaker(t)
        t += STRAINER_NS + CAP_NS
        assert v.start_shake(t, (790, 500))  # held, not moved: the hands are busy
        v.update(t + 40 * S)  # at 9 she asks now, 40 s on: the question's wait starts here
        assert v.busy and (said(v)[-1] == first) == question and len(said(v)) == 2 + question
    v.end_shake(t + 40 * S)
    v.update(t + 69 * S)
    assert len(said(v)) == 3
    v.update(t + 70 * S)  # her question unanswered for 30 s: the nudge
    assert said(v)[-1] == v.script.nudge.en


def test_a_reserved_guest_asks_less_and_a_guest_never_asks_the_same_twice(catalogue):
    theo = new(catalogue, "theo_park")
    t = exchange(theo, 0)
    theo.update(t + 15 * S)
    t = exchange(theo, t + 16 * S)
    theo.update(t + 15 * S)  # his curiosity is 1
    assert said(theo)[2:] == asked(catalogue, "theo_park", "stranger", 0) + [said(theo)[3]]
    assert said(theo)[-1] not in [q.en for q in theo.guest.questions["stranger"]]
    first = asked(catalogue, "margot_hale", "regular", 0)  # asked on an earlier visit
    margot = new(catalogue, stage="regular", script="margot_hale_regular", before=2, heard=first)
    assert margot.asked_before == tuple(first)
    t = exchange(margot, 0)
    margot.update(t + 15 * S)
    t = exchange(margot, t + 16 * S)
    margot.update(t + 15 * S)  # only those she has not asked (the user's request 2026-12-07)
    questions = [line for line in said(margot) if line.endswith("?")]
    assert questions[-2:] == asked(catalogue, "margot_hale", "regular", 1, 2)

    all_asked = asked(catalogue, "margot_hale", "stranger", 0, 1, 2)
    done = new(catalogue, before=1, heard=all_asked)  # every written one asked before
    t = exchange(done, 0)
    done.update(t + 15 * S)
    assert done.open_turn.reply and len(said(done)) == 2  # offline: no question, no repeat
    done.update(t + 30 * S)
    assert said(done)[-1] == done.guest.variants["nudge"][0].en  # unanswered: a nudge (visit 2)

    online = new(catalogue, before=1, heard=all_asked)
    online.ai_lines = True  # the AI writes a new one; nothing written stands in
    t = exchange(online, 0)
    online.update(t + 15 * S)
    assert online.cue.kind == "question" and online.cue.line is None
    assert not online.cue_said(None, t + 16 * S) and len(said(online)) == 2  # it failed: silence


def test_a_question_ends_the_reply_s_wait_so_silence_counts_each_on_its_own(catalogue):
    for level, cost in ((9, 0), (16, 5)):  # 15 s left after her reply: past 15 s at 16
        v = new(catalogue, level=level)
        t = exchange(v, 0)
        v.update(t + 15 * S)
        v.say("Two years.", t + 25 * S)  # her question answered 10 s after it
        v.leave()
        assert v.silence() == cost


def test_every_guest_asks_by_stage_and_an_unknown_stage_is_refused(catalogue):
    stages = [s.stage_id for s in catalogue.progression.stages]
    for guest in catalogue.characters.values():
        assert guest.curiosity and set(guest.questions) == set(stages)
        assert all(len(guest.questions[s]) > guest.curiosity for s in stages)
        texts = [(q.en, q.ko) for qs in guest.questions.values() for q in qs]
        assert len(set(texts)) == len(texts) and all(en and ko for en, ko in texts)
    theo = catalogue.characters["theo_park"].model_copy(update={"questions": {"pal": ()}})
    bad = dataclasses.replace(catalogue, characters={**catalogue.characters, "theo_park": theo})
    assert progression.problems(bad) == ["guest 'theo_park': questions for unknown stage 'pal'"]


def test_she_asks_at_the_bar_in_the_game(new_app, offline):  # noqa: F811
    app = new_app
    click(app, "new_game")
    click(app, "en")
    click(app, "open")
    send(app, "Evening!")  # her reply comes within the 2 s
    for _ in range(15):
        app.frame([], S)
    visit = app.scene.visit
    assert visit.lines[-1].text == visit.guest.questions["stranger"][0].en
