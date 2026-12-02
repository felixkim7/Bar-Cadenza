"""T023: the guest journal and the localization audit. Only facts a line has revealed are
known, a private one included once told, never one no line tells; each finished visit keeps
both sides of its conversation in the save's language and what was learned, and comes back
on reload; the Guests tab (Ctrl+J, or the pre-shift Guest journal button) fits, opens a
conversation and scrolls in ko and en; every locale key the code names exists in both."""

import itertools
import json
import re
from pathlib import Path
from typing import get_args

import pygame
import pytest
from test_visit import send

from bar_cadenza.app.audio import KINDS
from bar_cadenza.app.main import load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.catalogue import Expression, Flavor, Ice, Method, Preferences
from bar_cadenza.domain.encounter import Line, Outcome, VisitRecord
from bar_cadenza.domain.session import Session
from bar_cadenza.persistence.saves import Reason
from bar_cadenza.scenes.shell import Bar, PreShift
from bar_cadenza.systems.journal import journal
from bar_cadenza.systems.visit import REPLY_DELAY_NS, Visit, script_for_shift
from bar_cadenza.ui.journal import ROWS, VIEW
from bar_cadenza.ui.recipe_book import BOOK, CONTROLS, GAP, fitting

E = pygame.event.Event
ROOT = resource_root()


@pytest.fixture(scope="module")
def catalogue():
    return load_catalogue(ROOT)


def told(visit, n: int, now: int = 0) -> int:
    """`n` exchanges: the player says something, the guest replies."""
    for _ in range(n):
        visit.say("…", now)
        now += REPLY_DELAY_NS
        visit.update(now)
    return now


def test_a_fact_is_known_only_once_a_line_has_told_it(catalogue):
    v = Visit(catalogue, script_for_shift(catalogue, 1), 1, "en")
    [guest] = journal(catalogue, [], v.record)
    assert guest.here and guest.facts == [] and guest.visits == []
    assert guest.told == v.script.revealed  # her order told her tastes
    telling = v.script.before_serving
    for i, line in enumerate(telling):
        told(v, 1)
        assert v.lines[-1].text == line.en
        said = [fid for line in telling[: i + 1] for fid in line.reveals]
        [guest] = journal(catalogue, [], v.record)
        assert [f.fact_id for f in guest.facts] == said
    assert "margot_studio" not in v.facts  # her private savings: only after serving


def test_a_fact_no_line_tells_never_shows(catalogue):
    """Even with every line of every visit said, each guest's journal holds exactly what
    those lines reveal (since T028 Theo's private story is told on his return)."""
    records = []
    for script in catalogue.visits.values():
        lines = (*script.before_serving, *script.after_serving)
        facts = tuple(dict.fromkeys(f for line in lines for f in line.reveals))
        records.append(
            VisitRecord(
                f"x-{script.character_id}",
                1,
                script.character_id,
                None,
                Outcome.NOT_SERVED,
                facts=facts,
            )
        )
    shown = {g.character_id: {f.fact_id for f in g.facts} for g in journal(catalogue, records)}
    assert "theo_business_school" in shown["theo_park"]  # his return's line tells it
    assert "margot_studio" in shown["margot_hale"]  # private, but told after serving
    for cid, profile in catalogue.characters.items():
        assert shown[cid] <= set(profile.facts)


def test_the_journal_gathers_each_guests_visits(catalogue):
    citrus, sour = Preferences(likes=("citrus",)), Preferences(likes=("sour", "citrus"))
    first = VisitRecord(
        "shift1-margot_hale",
        1,
        "margot_hale",
        "bees_knees",
        Outcome.PLEASED,
        facts=("margot_sews",),
        told=citrus,
    )
    gone = VisitRecord("shift2-nobody", 2, "nobody", None, Outcome.NOT_SERVED)  # since removed
    second = VisitRecord(
        "shift3-margot_hale",
        3,
        "margot_hale",
        None,
        Outcome.NOT_SERVED,
        facts=("margot_sews", "margot_team_lead", "no_such_fact"),
        told=sour,
    )
    theo = VisitRecord("shift4-theo_park", 4, "theo_park", None, Outcome.NOT_SERVED)
    guests = journal(catalogue, [first, gone, second], theo)
    assert [g.character_id for g in guests] == ["theo_park", "margot_hale"]  # here first
    margot = guests[1]
    assert margot.visits == [first, second] and not margot.here
    assert [f.fact_id for f in margot.facts] == ["margot_sews", "margot_team_lead"]
    assert margot.told.likes == ("citrus", "sour")
    # a visit just saved is not also the one under way
    assert journal(catalogue, [first], first)[0].visits == [first]


def play_and_reload(app, lang):
    """A new game in `lang`: talk until she has told two facts, then the bar closes; then
    a reload from the save."""
    app.new_game(lang)
    app.go(Bar(app))
    app.frame([], 0)
    bar = app.scene
    for message in ("긴 하루였어요?", "무슨 일 하세요?", "그 드레스!", "멋지네요"):
        send(app, message)
    record = bar.visit.leave()
    app.finish_visit(record)
    app.visits, app.session = [], None
    assert app.continue_game() is None
    return record


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_the_conversation_and_what_was_learned_survive_a_reload(new_app, lang):
    app = new_app
    record = play_and_reload(app, lang)
    assert app.session.language == lang and app.visits == [record]
    script = app.catalogue.visits["margot_hale_first_visit"]
    said = [line.text for line in record.lines]
    assert said[0] == getattr(app.catalogue.characters["margot_hale"].opening, lang)
    assert said[1] == "긴 하루였어요?" and said[2] == getattr(script.before_serving[0], lang)
    assert record.lines[-1] == Line("guest", getattr(script.farewell, lang))
    assert record.facts == ("margot_team_lead", "margot_sews") and record.told == script.revealed
    [margot] = journal(app.catalogue, app.visits)
    assert [f.fact_id for f in margot.facts] == ["margot_team_lead", "margot_sews"]


def key(app, k, mod=0):
    app.frame([E(pygame.KEYDOWN, key=k, mod=mod, unicode="", scancode=0)], 0)


def press(app, at):
    app.frame([E(pygame.MOUSEMOTION, pos=at, rel=(0, 0), buttons=(0, 0, 0))], 0)
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=at, button=1)], 0)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=at, button=1)], 0)


def wheel(app, notches):
    for _ in range(abs(notches)):
        y = -1 if notches < 0 else 1
        app.frame([E(pygame.MOUSEWHEEL, x=0, y=y, flipped=False, precise_x=0.0, precise_y=y)], 0)


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_the_journal_opens_fits_and_scrolls(new_app, lang):
    app = new_app
    record = play_and_reload(app, lang)
    theo = VisitRecord("shift2-theo_park", 2, "theo_park", "daiquiri", Outcome.PLEASED)
    app.visits.append(theo)
    app.go(PreShift(app))
    app.frame([], 0)
    scene, view = app.scene, app.scene.book.journal
    press(app, scene.buttons.rects()[1].center)  # Guest journal
    assert scene.book_open and scene.book.tab == "guests" and not scene.searching
    assert view.selected == "theo_park"  # the latest seen first
    holds = scene.book.holds()
    assert all(BOOK.contains(r) for r in holds.values())
    for (a, ra), (b, rb) in itertools.combinations(holds.items(), 2):
        assert not ra.colliderect(rb), (a, b)
    f, t = view.f, app.t
    assert f[17].size(t("journal.hint"))[0] <= CONTROLS.w - CONTROLS.h - GAP  # whole
    for profile in app.catalogue.characters.values():  # each name whole in its row
        assert f[22].size(getattr(profile.name, lang))[0] <= ROWS.w - 6 - 68
    drinks = [getattr(r.name, lang) for r in app.catalogue.recipes.values()]
    longest = max(drinks, key=lambda name: f[15].size(name)[0])
    room = VIEW.w - 10 - 8 - 28  # a visit's row: its title over its outcome, each whole
    title = t("journal.visit_row", n=12, drink=longest)
    assert fitting(f, (19, 17, 15), title, room).size(title)[0] <= room
    assert all(f[15].size(t(f"journal.outcome.{o}"))[0] <= room for o in Outcome)

    press(app, holds["book:journal:guest:margot_hale"].center)
    assert view.selected == "margot_hale" and view.opened is None
    key(app, pygame.K_PAGEDOWN)
    visit = scene.book.holds()["book:journal:visit:shift1-margot_hale"]
    press(app, visit.center)
    assert view.opened == "shift1-margot_hale" and view.detail_scroll == 0
    scene.draw(app.screen)
    at = VIEW.center
    app.frame([E(pygame.MOUSEMOTION, pos=at, rel=(0, 0), buttons=(0, 0, 0))], 0)
    wheel(app, -50)  # to the end of the conversation, clamped
    scene.draw(app.screen)
    bottom = view.detail_scroll
    blocks = view.blocks(journal(app.catalogue, app.visits)[1], VIEW.w - 10)
    assert bottom == sum(h for h, _, _ in blocks) - VIEW.h > 0
    assert len(record.lines) * 2 < len(blocks)  # each line under its speaker
    wheel(app, 3)
    assert view.detail_scroll == bottom - 3 * 40
    wheel(app, 50)
    press(app, scene.book.holds()["book:journal:back"].center)
    assert view.selected == "margot_hale" and view.opened is None
    press(app, scene.book.holds()["book:journal:visit:shift1-margot_hale"].center)
    key(app, pygame.K_UP)  # the guest above: the conversation closes
    assert view.selected == "theo_park" and view.opened is None

    press(app, scene.book.holds()["book:tab:recipes"].center)  # its search types here
    assert scene.book.tab == "recipes" and scene.searching
    app.frame([E(pygame.TEXTINPUT, text="gin")], 0)
    assert scene.book.query() == "gin"
    key(app, pygame.K_ESCAPE)
    assert not scene.book_open and not scene.searching
    key(app, pygame.K_j, pygame.KMOD_CTRL)
    assert scene.book_open and scene.book.tab == "guests"


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_in_the_bar_ctrl_j_shows_what_the_guest_tells_as_she_tells_it(new_app, lang):
    app = new_app
    app.session = Session(language=lang)
    app.go(Bar(app))
    app.frame([], 0)
    bar = app.scene
    key(app, pygame.K_j, pygame.KMOD_CTRL)
    assert bar.book_open and bar.book.tab == "guests" and bar.router.field is bar.field
    view = bar.book.journal
    assert view.guests()[0].here and view.guests()[0].facts == []
    for message in ("one", "two", "three"):  # typing goes to the chat, the book open
        send(app, message)
    assert bar.book_open and [line.text for line in bar.visit.lines if line.speaker == "you"] == [
        "one",
        "two",
        "three",
    ]
    assert [f.fact_id for f in view.guests()[0].facts] == ["margot_team_lead"]
    bar.draw(app.screen)
    press(app, bar.router.holds["book:tab:recipes"].center)
    assert bar.book.tab == "recipes" and bar._searching()
    press(app, bar.router.holds["book:tab:guests"].center)
    assert bar.book.tab == "guests" and bar.router.field is bar.field


def test_every_locale_key_the_code_names_is_in_both_languages():
    """Literal keys anywhere in the code, and the families built from the rules' values."""
    strings = {
        lang: json.loads((ROOT / f"content/locales/{lang}.json").read_text(encoding="utf-8"))
        for lang in ("ko", "en")
    }
    assert strings["ko"].keys() == strings["en"].keys()
    spaces = "|".join(sorted({k.split(".")[0] for k in strings["en"]}))
    literal = re.compile(rf'"((?:{spaces})\.[a-z0-9_.]*[a-z0-9_])"')
    named = {
        m.group(1)
        for path in Path(ROOT, "src").rglob("*.py")
        for m in literal.finditer(path.read_text(encoding="utf-8"))
    }
    families = {
        "flavor.": get_args(Flavor),
        "book.ice.": get_args(Ice),
        "bar.method.": [m.value for m in Method],
        "book.method.": [m.value for m in Method],
        "bar.mood.": [e for e in get_args(Expression) if e != "neutral"],
        "journal.outcome.": [o.value for o in Outcome],
        "save.": get_args(Reason),
        "book.tab.": ["recipes", "guests"],
        "volume.": KINDS,
    }
    named |= {prefix + value for prefix, values in families.items() for value in values}
    assert len(named) > 150
    for lang in ("ko", "en"):
        assert sorted(named - strings[lang].keys()) == [], lang
