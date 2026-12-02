"""T027: guests' memory. A visit the AI answered in leaves a summary to make in the same save
transaction; the summary is checked and applied once; refusals are counted and given up on;
evidence rests on the visit's lines; Delete save removes the memory with the save."""

import pygame
from conftest import E

from bar_cadenza.ai.client import accept_summary, build_summary, summary_items
from bar_cadenza.ai.memory import mock_summaries
from bar_cadenza.app.main import load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.encounter import Line, Outcome, VisitRecord
from bar_cadenza.domain.memory import remember
from bar_cadenza.domain.session import Session
from bar_cadenza.persistence.saves import (
    MAX_ATTEMPTS,
    apply_summary,
    create_save,
    latest_save,
    load_memory,
    load_visits,
    pending_summaries,
    record_visit,
    summary_failed,
    summary_sent,
)
from bar_cadenza.scenes.shell import MainMenu

CATALOGUE = load_catalogue(resource_root())
LINES = (
    Line("guest", "Evening. Something bright, please."),
    Line("you", "Did you make that dress yourself?"),
    Line("guest", "I did. I sew in the evenings, it keeps me sane."),
)


def visit(n=1, mode="mock", lines=LINES):
    return VisitRecord(
        f"shift{n}-margot_hale", n, "margot_hale", "bees_knees", Outcome.PLEASED, lines,
        ("margot_sews",), mode=mode, fact_lines=(("margot_sews", 2),),
    )  # fmt: skip


def summarize(path, record, language="en"):
    """Build, 'send' (the mock backend) and check one summary, as the App does."""
    summaries, items = load_memory(path)
    request = build_summary(
        record, load_visits(path), summaries, items, CATALOGUE, language, "a" * 32
    )
    summary_sent(path, record.encounter_id, request.request_id, "hash")
    reply = accept_summary(mock_summaries(CATALOGUE)(request.model_dump_json().encode()), request)
    return request, reply


def test_a_visit_keeps_its_mode_and_fact_lines_and_only_an_ai_visit_waits_for_a_summary(tmp_path):
    path = create_save(tmp_path, Session("en"))
    record_visit(path, visit(1, mode="offline"))
    record_visit(path, visit(2))
    assert load_visits(path) == [visit(1, mode="offline"), visit(2)]
    assert pending_summaries(path) == [("shift2-margot_hale", "margot_hale")]


def test_a_summary_is_applied_once_with_evidence_from_the_visit(tmp_path):
    path = create_save(tmp_path, Session("en"))
    record_visit(path, visit(1))
    record_visit(path, visit(2))
    first = load_visits(path)[0]
    request, reply = summarize(path, first)
    assert [line.line_id for line in request.lines] == [
        f"{first.encounter_id}#{i}" for i in range(3)
    ]
    assert request.told_facts == ("margot_sews",)
    items = summary_items(reply, request)
    assert items[0].evidence == (f"{first.encounter_id}#2",) and items[0].status == "confirmed"
    assert apply_summary(path, first.encounter_id, request.request_id, reply.summary, items)
    assert not apply_summary(path, first.encounter_id, request.request_id, reply.summary, items)
    summaries, stored = load_memory(path)
    assert summaries == {"margot_hale": reply.summary} and stored == items
    # the guest's next visit is next, and builds on the first
    assert pending_summaries(path) == [("shift2-margot_hale", "margot_hale")]
    second, _ = summarize(path, load_visits(path)[1])
    assert second.previous_summary == reply.summary
    assert items[0].item_id in {note.item_id for note in second.notes}
    memory = remember("margot_hale", load_visits(path), stored, CATALOGUE, "en")
    fact = next(i for i in memory if i.kind == "fact")
    assert fact.evidence == (f"{first.encounter_id}#2",)  # the line that told it


def test_a_stale_answer_is_not_applied_and_refusals_give_up(tmp_path):
    path = create_save(tmp_path, Session("ko"))
    record_visit(path, visit(1))
    eid = visit(1).encounter_id
    summary_sent(path, eid, "b" * 32, "hash")
    assert not apply_summary(path, eid, "c" * 32, "요약", [])  # answers an older request
    summary_failed(path, eid, counted=False)  # unreachable: stays, uncounted
    for _ in range(MAX_ATTEMPTS - 1):
        summary_failed(path, eid, counted=True)
    assert pending_summaries(path)
    summary_failed(path, eid, counted=True)
    assert pending_summaries(path) == [] and load_visits(path) == [visit(1)]  # the visit stays


def test_the_mock_game_summarizes_a_finished_visit_in_the_background(new_app):
    app = new_app
    app.connect({"BAR_CADENZA_AI_MODE": "mock"})
    app.new_game("ko")
    app.finish_visit(
        visit(1, lines=(Line("guest", "안녕하세요."), Line("guest", "바느질을 해요.")))
    )
    for _ in range(200):
        app.frame([], 0)
        if not app.sent:
            break
        pygame.time.wait(5)
    summaries, items = load_memory(app.save_path)
    assert summaries["margot_hale"].startswith(CATALOGUE.characters["margot_hale"].name.ko)
    assert items[0].text == "바느질을 해요." and pending_summaries(app.save_path) == []


def click(app, action):
    menu = app.scene
    at = menu.buttons.rects()[[a for a, _ in menu.buttons.items].index(action)].center
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=at, button=1)], 0)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=at, button=1)], 0)


def test_delete_save_asks_once_more_then_deletes_the_save_and_its_memory(new_app):
    app = new_app
    app.new_game("en")
    app.finish_visit(visit(1))
    app.go(MainMenu(app))
    click(app, "delete_save")
    assert app.scene.notice == "menu.delete_confirm" and latest_save(app.saves)
    click(app, "settings")  # anything else cancels
    click(app, "back")
    click(app, "delete_save")
    click(app, "delete_save")
    assert app.scene.notice == "menu.deleted" and latest_save(app.saves) is None
    click(app, "delete_save")
    assert app.scene.notice == "menu.no_save"
