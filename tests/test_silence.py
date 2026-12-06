"""T033C round 2 (D050, D057): silence by level. Free at beginner levels; from level 8 every
wait counts from the guest's line to the player's first keystroke, busy hands or not; at
levels 8-14 each past 20 s costs 5 (at most 15), at 15-20 each past 15 s costs 5 (at most
20); only a judged conversation loses it, its band (tip, XP) following; saved with the result."""

import sqlite3

import pytest
from test_results import DRINK, EID, frames_until, visit

from bar_cadenza.app.main import load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.encounter import GuestTurn
from bar_cadenza.domain.session import Session
from bar_cadenza.persistence import saves
from bar_cadenza.persistence.saves import create_save, load_results, record_visit
from bar_cadenza.scenes.shell import Results
from bar_cadenza.systems.progression import Progress, Unlocks
from bar_cadenza.systems.rapport import Rapport, less_silence, silence
from bar_cadenza.systems.results import to_row
from bar_cadenza.systems.visit import REPLY_DELAY_NS, Visit

S = 1_000_000_000


@pytest.fixture(scope="module")
def catalogue():
    return load_catalogue(resource_root())


def waits(*seconds, busy=0) -> list[GuestTurn]:
    """Turns answered `seconds` after the guest's line (each 100 s apart), hands busy for
    `busy` s of each."""
    return [
        GuestTurn(said_ns=i * 100 * S, answered_ns=i * 100 * S + int(s * S), busy_ns=busy * S)
        for i, s in enumerate(seconds)
    ]


def test_a_long_wait_costs_by_the_levels_band_and_busy_hands_do_not_matter(catalogue):
    p = catalogue.progression
    long = waits(25, 19, 40, busy=40)  # the hands busy all the while: it counts all the same
    assert silence(p, 3, long, 10**12) == 0  # beginner levels: free
    assert silence(p, 9, long, 10**12) == 10  # two past 20 s, 5 each
    assert silence(p, 9, waits(30, 30, 30, 30), 10**12) == 15  # at most 15
    assert silence(p, 16, waits(16, 14), 10**12) == 5  # advanced: past 15 s
    assert silence(p, 16, waits(*[16] * 6), 10**12) == 20  # at most 20
    typing = [GuestTurn(said_ns=0, started_ns=10 * S, answered_ns=60 * S)]  # typed in 10 s
    assert silence(p, 9, typing, 10**12) == 0
    unanswered = [GuestTurn(said_ns=0)]  # never answered: until the visit's end
    assert silence(p, 9, unanswered, 30 * S) == 5 and silence(p, 9, unanswered, 15 * S) == 0
    assert silence(None, 9, long, 0) == silence(p, None, long, 0) == 0


def test_only_a_judged_score_loses_it_and_its_band_follows(catalogue):
    b = catalogue.balance
    assert less_silence(Rapport(50, "neutral"), 15, b) == Rapport(35, "low")
    assert less_silence(Rapport(75, "high"), 10, b) == Rapport(65, "neutral")
    assert less_silence(Rapport(10, "low"), 20, b).score == 0
    not_judged = Rapport(None, "neutral", "offline")
    assert less_silence(not_judged, 20, b) == not_judged


def test_a_visit_measures_its_waits_at_the_players_level(catalogue):
    script = catalogue.visits["theo_park_first_visit"]
    progress = Progress(Unlocks(catalogue), 9)
    v = Visit(catalogue, script, 1, "en", progress=progress)  # his greeting said at 0
    v.say("Hi!", 30 * S)  # 30 s after it: one long wait
    v.update(30 * S + REPLY_DELAY_NS)  # his next line
    v.say("Nice.", 33 * S)
    v.update(33 * S + REPLY_DELAY_NS)
    v.update(34 * S, typing=True)  # typing ends the wait
    v.leave()
    assert v.silence() == 5
    beginner = Visit(catalogue, script, 1, "en", progress=Progress(Unlocks(catalogue), 3))
    beginner.say("Hi!", 60 * S)
    beginner.leave()
    assert beginner.silence() == 0


def test_the_judged_score_drops_with_the_tip_and_xp_and_details_say_why(new_app):
    app = new_app
    app.connect({"BAR_CADENZA_AI_MODE": "mock"})  # the mock judges 50, neutral
    app.new_game("en")
    app.finish_visit(visit(), DRINK, (), None, None, None, 15)
    frames_until(app, lambda: not app.results[EID].pending)
    result = app.results[EID]
    assert (result.rapport.score, result.rapport.band, result.silence) == (35, "low", 15)
    assert (
        result.tip(app.catalogue.balance)
        == app.cash - app.catalogue.balance.starting_cash - result.sale
    )
    (row,) = load_results(app.save_path)
    assert (row.score, row.band, row.silence) == (35, "low", 15)
    app.go(Results(app))
    talk = [r for _, _, r in app.scene.talk_rows(2000)]
    assert app.t("results.silence", points=15) in talk


def test_an_offline_visit_keeps_its_silence_unspent_and_older_saves_have_none(new_app, monkeypatch):
    app = new_app
    app.new_game("en")
    app.finish_visit(visit(mode="offline"), DRINK, (), None, None, None, 10)
    result = app.results[EID]
    assert result.rapport.score is None and result.rapport.band == "neutral"  # not judged
    assert result.silence == 10 and to_row(result).silence == 10
    monkeypatch.setattr(saves, "MIGRATIONS", saves.MIGRATIONS[:7])
    monkeypatch.setattr(saves, "SCHEMA_VERSION", 7)
    old = create_save(app.saves, Session("en"))  # as T032 to T033C round 1 wrote it
    record_visit(old, visit(mode="offline"))
    db = sqlite3.connect(old)
    with db:
        db.execute(
            "INSERT INTO results (encounter_id, craft, fit, findings, status, band, updated_at)"
            " VALUES (?, 80, 90, '[]', 'final', 'neutral', 'then')",
            (EID,),
        )
    db.close()
    monkeypatch.undo()
    assert load_results(old)[0].silence == 0
