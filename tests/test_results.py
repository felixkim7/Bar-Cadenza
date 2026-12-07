"""T030: a finished visit's result. It is written once, with the visit; judged once (a repeat,
a late answer or a reload changes nothing); a failed judgement says why and may be retried
with the very same request; leaving the results screen settles it (D044); the screen shows the
drink and the conversation in both languages, inside its panels."""

import sqlite3
import threading

import pygame
import pytest
from conftest import E, glass_on
from test_visit_pacing import serve

from bar_cadenza.ai.client import transport
from bar_cadenza.ai.dialogue import ErrorCode, ErrorResponse
from bar_cadenza.ai.jobs import JobRunner
from bar_cadenza.ai.rapport import PROMPT_VERSION, Judged, RapportReply, mock_rapports
from bar_cadenza.domain.encounter import Line, Outcome, VisitRecord
from bar_cadenza.domain.session import Session
from bar_cadenza.persistence import saves
from bar_cadenza.persistence.saves import (
    SCHEMA_VERSION,
    SaveError,
    apply_judgement,
    create_save,
    judgement_failed,
    load_results,
    record_visit,
    settle_results,
)
from bar_cadenza.scenes.shell import (
    DRINK_PANEL,
    TALK_PANEL,
    Bar,
    PreShift,
    Results,
    _draw_frame,
    result_width,
)
from bar_cadenza.systems.evaluation import Evaluation, Finding
from bar_cadenza.systems.rapport import Rapport, assess, not_judged
from bar_cadenza.systems.results import Result, from_row, to_row

EID = "shift1-margot_hale"
LINES = (
    Line("guest", "Evening. Something bright, please."),
    Line("you", "Did you make that dress yourself?"),
    Line("guest", "I did. I sew in the evenings, it keeps me sane."),
    Line("you", "It shows. One Bee's Knees, as bright as the dress."),
)
DRINK = Evaluation(
    80,
    90,
    Outcome.PLEASED,
    (
        Finding("craft", "under", 10, {"ingredient": "lemon_juice", "ml": 7.5}, ("e2",)),
        Finding("fit", "no_liked_flavor", 10, {"flavors": ("sweet", "sour")}),
    ),
)


def visit(n=1, mode="mock", lines=LINES):
    return VisitRecord(
        f"shift{n}-margot_hale", n, "margot_hale", "bees_knees", Outcome.PLEASED, lines, mode=mode
    )


def judged(level, index=1, note="You asked about the dress she made."):
    return Judged(evidence=(f"{EID}#{index}",), note=note, level=level)


def reply(**levels) -> RapportReply:
    names = ("attention", "relevance", "boundaries", "continuity", "respect")
    return RapportReply(**{n: judged(levels[n]) if n in levels else None for n in names})


def pending(eid=EID):
    return to_row(Result(eid, DRINK, Rapport(None, "neutral"), pending=True))


def frames_until(app, done, limit=400):
    for _ in range(limit):
        app.frame([], 0)
        if done():
            return
        pygame.time.wait(5)
    raise AssertionError("not done in time")


def click(app, action):
    scene = app.scene
    at = scene.buttons.rects()[[a for a, _ in scene.buttons.items].index(action)].center
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=at, button=1)], 0)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=at, button=1)], 0)


def judge_with(app, post):
    """The app's judgements go to `post` instead of the mock backend."""
    app.judge.shutdown()
    app.judge = JobRunner(transport(post), 1)


def test_a_result_comes_back_from_its_row_as_it_was(new_app):
    balance = new_app.catalogue.balance
    for result in (
        Result(EID, DRINK, assess(reply(attention=3, respect=4), balance)),
        Result(EID, None, not_judged("insufficient", reply(attention=2))),
        Result(EID, DRINK, Rapport(None, "neutral", "network"), pending=True),
    ):
        row = to_row(result)
        assert from_row(row, Outcome.PLEASED) == result
        assert row.rubric == (PROMPT_VERSION if result.rapport.reply else None)


def test_the_result_is_written_with_its_visit_once(tmp_path):
    path = create_save(tmp_path, Session("en"))
    assert record_visit(path, visit(), pending())
    assert not record_visit(path, visit(), to_row(Result(EID, None, not_judged("offline"))))
    assert load_results(path) == [pending()]  # a repeat changes nothing
    refused = pending("shift2-margot_hale")._replace(craft=101)  # one transaction: neither
    with pytest.raises(SaveError):
        record_visit(path, visit(2), refused)
    db = sqlite3.connect(path)
    assert db.execute("SELECT count(*) FROM visits").fetchone() == (1,)
    db.close()


def test_a_judgement_is_applied_once_and_never_after_settling(tmp_path, new_app):
    path = create_save(tmp_path, Session("en"))
    record_visit(path, visit(), pending())
    done = to_row(
        Result(EID, DRINK, assess(reply(attention=3, respect=3), new_app.catalogue.balance))
    )
    assert apply_judgement(path, done, xp=50) and not apply_judgement(path, done, xp=99)
    assert load_results(path) == [done._replace(xp=50)]  # its XP once (T032)
    failed, late = pending("shift2-margot_hale"), pending("shift3-margot_hale")
    record_visit(path, visit(2), failed)
    record_visit(path, visit(3), late)
    judgement_failed(path, failed.encounter_id, "network")
    settle_results(path, xps={late.encounter_id: 10})
    rows = load_results(path)
    assert [(r.pending, r.why, r.score, r.xp) for r in rows[1:]] == [
        (False, "network", None, 0),
        (False, "late", None, 10),
    ]
    assert not apply_judgement(path, done._replace(encounter_id=late.encounter_id))
    assert load_results(path) == rows


def test_an_older_save_gains_results_and_its_visit_shows_none(new_app, monkeypatch):
    app = new_app
    monkeypatch.setattr(saves, "MIGRATIONS", saves.MIGRATIONS[:4])
    monkeypatch.setattr(saves, "SCHEMA_VERSION", 4)
    path = create_save(app.saves, Session("en"))  # as T027 to T029 wrote it
    record_visit(path, visit(mode="offline"))
    monkeypatch.undo()
    assert app.continue_game() is None and load_results(path) == []
    db = sqlite3.connect(path)
    assert db.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,)
    db.close()
    app.go(Results(app))
    rows = [row for _, _, row in app.scene.talk_rows(2000)]
    assert app.t("results.why.unrecorded") in rows


def test_a_damaged_result_is_refused_and_the_save_left_alone(new_app):
    app = new_app
    app.new_game("en")
    app.finish_visit(visit(mode="offline"), DRINK)
    db = sqlite3.connect(app.save_path)
    with db:
        db.execute("UPDATE results SET judgement = '{\"attention\": 7}'")
    db.close()
    before = app.save_path.read_bytes()
    assert app.continue_game() == "save.unreadable"
    assert app.save_path.read_bytes() == before


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_mock_judges_a_finished_visit_and_the_screen_shows_it(new_app, lang):
    app = new_app
    app.connect({"BAR_CADENZA_AI_MODE": "mock"})
    app.new_game(lang)
    app.finish_visit(visit(), DRINK, [3])
    assert app.results[EID].pending
    frames_until(app, lambda: not app.results[EID].pending)
    rapport = app.results[EID].rapport
    assert (rapport.score, rapport.band, rapport.why) == (50, "neutral", None)  # it cannot judge
    (row,) = load_results(app.save_path)
    assert (row.pending, row.score, row.rubric) == (False, 50, PROMPT_VERSION)
    app.go(Results(app))
    t = app.t
    talk = [row for _, _, row in app.scene.talk_rows(TALK_PANEL.w)]
    mood = t("results.mood.neutral")
    margot = getattr(app.catalogue.characters["margot_hale"].name, lang)
    assert talk[:2] == [margot, t("results.score", score=50, mood=mood)]  # by guest (T033)
    assert t("results.area.attention") in talk and t("results.area.respect") in talk
    assert ("모의 평가입니다." if lang == "ko" else "A mock assessment.") in talk
    assert any(row.startswith("  “It shows.") for row in talk)  # the line it rests on
    drink = [row for _, _, row in app.scene.drink_rows(DRINK_PANEL.w)]
    assert f"{t('eval.craft')}\t80/100" in drink and f"{t('eval.fit')}\t90/100" in drink
    assert any(row.endswith("\t-10") for row in drink)  # a finding with its cost


def test_a_failed_judgement_says_why_and_retry_sends_the_very_same_request(new_app, caplog):
    app = new_app
    app.connect({"BAR_CADENZA_AI_MODE": "mock"})
    app.new_game("en")
    sent, mock = [], mock_rapports(app.catalogue)

    def flaky(body):
        sent.append(body)
        if len(sent) == 1:
            raise OSError("no route")
        return mock(body)

    judge_with(app, flaky)
    app.finish_visit(visit(), DRINK)
    frames_until(app, lambda: app.results[EID].rapport.why == "network")
    app.go(Results(app))
    app.frame([], 0)
    assert app.results[EID].pending and app.can_retry(EID)
    assert app.t("bar.ai_failed.network") in [r for _, _, r in app.scene.talk_rows(2000)]
    click(app, "retry")
    frames_until(app, lambda: not app.results[EID].pending)
    assert app.results[EID].rapport.score == 50 and sent[0] == sent[1]
    assert "no judgement for a visit (network)" in caplog.text  # the code only
    assert "dress" not in caplog.text and "no route" not in caplog.text
    assert [a for a, _ in app.scene.buttons.items] == ["page", "next", "menu"]  # no Retry now


@pytest.mark.parametrize(
    "code", [ErrorCode.BUDGET_EXHAUSTED, ErrorCode.UNAUTHORIZED, ErrorCode.INVALID_CONTEXT]
)
def test_spent_refused_or_unusable_judgements_get_no_retry(new_app, code):
    app = new_app
    app.connect({"BAR_CADENZA_AI_MODE": "mock"})
    app.new_game("ko")
    judge_with(app, lambda body: (402, ErrorResponse(error=code).model_dump_json().encode()))
    app.finish_visit(visit(), DRINK)
    frames_until(app, lambda: app.results[EID].rapport.why == code)
    app.go(Results(app))
    app.frame([], 0)
    assert not app.can_retry(EID) and "retry" not in dict(app.scene.buttons.items)
    assert app.t(f"results.why.{code}") in [r for _, _, r in app.scene.talk_rows(2000)]


def blocked(app):
    """Judgements that wait until the returned event is set, then answer like the mock."""
    gate, mock = threading.Event(), mock_rapports(app.catalogue)
    judge_with(app, lambda body: gate.wait(5) and mock(body))
    return gate


def test_leaving_while_it_is_judged_settles_it_and_a_later_answer_changes_nothing(new_app):
    app = new_app
    app.connect({"BAR_CADENZA_AI_MODE": "mock"})
    app.new_game("en")
    gate = blocked(app)
    app.finish_visit(visit(), DRINK)
    app.go(Results(app))
    app.frame([], 0)
    talk = [r for _, _, r in app.scene.talk_rows(2000)]
    assert talk[1] == app.t("results.judging") and app.t("results.leave_hint") in talk
    click(app, "next")
    assert isinstance(app.scene, PreShift) and app.session.shift == 2
    settled = app.results[EID]
    assert not settled.pending and settled.rapport == not_judged("late")
    gate.set()
    for _ in range(40):
        app.frame([], 0)
        pygame.time.wait(5)
    assert app.results[EID] == settled
    (row,) = load_results(app.save_path)
    assert (row.pending, row.why, row.score) == (False, "late", None)


def test_quitting_while_it_is_judged_settles_it_on_the_next_load(new_app):
    app = new_app
    app.connect({"BAR_CADENZA_AI_MODE": "mock"})
    app.new_game("en")
    gate = blocked(app)
    app.finish_visit(visit(), DRINK)
    assert load_results(app.save_path)[0].pending
    gate.set()
    app._stop()  # the game quits before the answer is taken
    assert app.continue_game() is None
    assert app.results[EID] == Result(EID, DRINK, not_judged("late"), sale=800)
    assert load_results(app.save_path)[0].why == "late" and not app.judging
    assert app.cash == 20_000 + 800 + 120  # the sale and, not judged, the neutral tip (T031)


def test_scripted_silent_and_offline_visits_are_final_at_once(new_app):
    app = new_app
    app.connect({"BAR_CADENZA_AI_MODE": "mock"})
    app.new_game("en")
    app.finish_visit(visit(1, mode="offline"))
    app.finish_visit(visit(2, lines=LINES[:1]))
    app.go_offline()
    app.finish_visit(visit(3))
    whys = [(r.pending, r.why) for r in load_results(app.save_path)]
    assert whys == [(False, "offline"), (False, "silent"), (False, "offline")]
    assert not app.judging


def test_closing_the_bar_keeps_the_served_drinks_evaluation(new_app):
    app = new_app
    app.new_game("en")
    app.go(Bar(app))
    app.frame([], 0)
    v = app.scene.visit
    glass_on(v)
    serve(v, app.sim.sim_ns)
    app.scene._button("close")
    assert isinstance(app.scene, Results)
    result = app.results[v.encounter.encounter_id]
    assert result.drink == v.evaluation and result.rapport == not_judged("offline")


def nothing_below(app, screen, panel) -> bool:
    """No row is drawn past the panel's bottom edge (right of the save's notice): only the
    menus' painting shows there (D058), give or take a level of rounding where a faint edge
    blends into it (a row of text differs by far more)."""
    back = pygame.Surface(screen.get_size())
    _draw_frame(app, back, "")
    strip = [
        (x, y) for x in range(800, panel.right - 60) for y in range(panel.bottom, panel.bottom + 6)
    ]
    return all(
        max(abs(a - b) for a, b in zip(screen.get_at(at)[:3], back.get_at(at)[:3])) <= 2
        for at in strip
    )


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_screen_fits_its_panels_and_scrolls_a_long_judgement(new_app, lang):
    app = new_app
    app.new_game(lang)
    long = "가나다라마바사아자차" * 12 if lang == "ko" else "A careful, attentive note. " * 5
    lines = (*LINES, Line("you", long * 2))
    app.finish_visit(visit(lines=lines), DRINK)
    names = ("attention", "relevance", "boundaries", "continuity", "respect")
    full = RapportReply(**{n: judged(3, index=4, note=long[:120]) for n in names})
    app.results[EID] = Result(EID, DRINK, assess(full, app.catalogue.balance))
    app.go(Results(app))
    app.scene.page = "details"  # the panels (T033: the night's summary comes first)
    screen = app.screen
    app.frame([], 0)
    for panel, rows in (
        (DRINK_PANEL, app.scene.drink_rows(result_width(DRINK_PANEL))),
        (TALK_PANEL, app.scene.talk_rows(result_width(TALK_PANEL))),
    ):
        for font, _, row in rows:
            name, _, amount = row.partition("\t")
            assert font.size(name)[0] + font.size(amount)[0] <= result_width(panel), row
    assert ("talk", 1) in app.scene.arrows and ("talk", -1) not in app.scene.arrows
    assert nothing_below(app, screen, TALK_PANEL)
    app.frame([E(pygame.MOUSEMOTION, pos=TALK_PANEL.center, rel=(0, 0), buttons=(0, 0, 0))], 0)
    for _ in range(20):
        app.frame([E(pygame.MOUSEWHEEL, x=0, y=-1, flipped=False)], 0)
    assert app.scene.scroll["talk"] > 0 and ("talk", 1) not in app.scene.arrows
    assert nothing_below(app, screen, TALK_PANEL)
    assert screen.get_at(TALK_PANEL.center)  # drawn without error
