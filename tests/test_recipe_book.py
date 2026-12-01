"""T018: the recipe book. Found by English or Korean name or ingredient, as typed (a Korean
syllable mid-composition, initial consonants alone); filtered by method, base spirit,
flavor and what can be made now; locked recipes shown with why. In the bar it opens over
the stage without pausing, keeps the chat draft, scrolls, and pins a recipe to the card."""

import itertools

import pygame
import pytest

from bar_cadenza.domain.session import Session
from bar_cadenza.scenes.shell import Bar
from bar_cadenza.systems.recipe_book import RecipeBook, fold, initials
from bar_cadenza.ui.recipe_book import BOOK, LIST_W

S = 1_000_000_000
E = pygame.event.Event
UNLOCKED = {"bees_knees", "daiquiri", "gin_rickey", "old_fashioned"}  # at level 1


@pytest.fixture
def book(new_app):
    return RecipeBook(new_app.catalogue, "en")


def test_found_by_either_language_or_an_ingredient_as_typed(book):
    assert fold("Crème  de-Cassis") == "cremedecassis" and initials("네그로니") == "ㄴㄱㄹㄴ"
    for query in ("negroni", "NEG roni", "네그로니", "네그", "campari", "캄파리"):
        assert book.search(query) == ["negroni"], query
    assert book.search("넥") == ["negroni"]  # 네그 being typed: ㄱ still on 네
    assert book.search("ㄴㄱㄹㄴ") == ["negroni"]  # initial consonants
    assert book.search("dry mar") == ["dry_martini"]  # every word, anywhere in a name
    assert set(book.search("lemon")) == {
        "bees_knees",
        "dry_martini",
        "sidecar",
        "perfect_manhattan",
    }
    assert book.search("gin xyz") == []
    found = book.search()
    assert set(found) == set(book.recipes) and set(found[:4]) == UNLOCKED  # unlocked first


def test_filters_any_within_a_group_all_across_groups(book):
    assert set(book.search(methods={"build"})) == {"old_fashioned", "gin_rickey", "negroni"}
    assert set(book.search(methods={"build", "stir"})) >= {"manhattan", "negroni"}
    assert set(book.search(flavors={"bitter", "floral"})) == {"negroni", "bees_knees"}
    assert book.search(methods={"stir"}, spirits={"gin"}) == ["dry_martini"]
    assert book.search("gin", flavors={"sour"}, makeable=True) == ["gin_rickey"]
    assert set(book.search(makeable=True)) == UNLOCKED
    assert book.spirits() == ["gin", "white_rum", "cognac", "rye_whiskey"]


def test_locked_and_unstocked_recipes_say_why(new_app):
    book = RecipeBook(new_app.catalogue, "en")
    assert book.locked("negroni") == 3 and book.locked("daiquiri") is None
    assert not book.makeable("negroni") and book.makeable("daiquiri")
    book = RecipeBook(new_app.catalogue, "en", level=3)
    book.stocked.discard("campari")  # no bottle of it at the bar
    assert book.missing("negroni") == ["campari"] and not book.makeable("negroni")


def open_bar(app, lang="en") -> Bar:
    app.session = Session(language=lang)
    app.go(Bar(app))
    app.frame([], 0)
    return app.scene


def key(app, k, mod=0, dt=0):
    app.frame([E(pygame.KEYDOWN, key=k, mod=mod, unicode="", scancode=0)], dt)


def press(app, at):
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=at, button=1)], 0)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=at, button=1)], 0)


def click(app, name):
    press(app, app.scene.router.holds[name].center)


def test_typing_in_the_book_keeps_the_chat_draft_and_time_going(new_app):
    app = new_app
    bar = open_bar(app)
    app.frame([E(pygame.TEXTINPUT, text="Hi")], 0)
    key(app, pygame.K_RETURN)  # said: the guest answers after a moment
    heard = len(bar.visit.lines)
    app.frame([E(pygame.TEXTINPUT, text="one more"), E(pygame.TEXTEDITING, text="ㅎ")], 0)
    key(app, pygame.K_f, pygame.KMOD_CTRL)  # the composition is kept in the draft
    assert bar.book_open and bar.router.field is bar.book.field and bar.field.text == "one moreㅎ"
    start = app.sim.sim_ns
    app.frame([E(pygame.TEXTINPUT, text="daiq")], S)
    app.frame([], S)
    assert app.sim.sim_ns - start == 2 * S and not bar.paused  # time goes on
    assert len(bar.visit.lines) > heard  # and the guest talks on
    assert bar.book.found() == ["daiquiri"] and bar.field.text == "one moreㅎ"
    click(app, "book:chat")  # typing there again, then back to the search
    app.frame([E(pygame.TEXTINPUT, text="!")], 0)
    click(app, "book:search")
    assert bar.field.text == "one moreㅎ!" and bar.book.field.text == "daiq"
    lines = len(bar.visit.lines)
    key(app, pygame.K_RETURN)  # Enter in the search pins, never sends
    assert bar.visit.recipe_id == "daiquiri" and not bar.book_open
    assert len(bar.visit.lines) == lines and bar.field.text == "one moreㅎ!"
    assert bar.router.field is bar.field and bar.router.text_focus


def test_esc_closes_the_book_before_it_pauses(new_app):
    app = new_app
    bar = open_bar(app)
    click(app, "panel:transcript")  # (a panel's arrow still works with it open)
    press(app, bar.buttons.rects()[0].center)  # the Recipe book button
    assert bar.book_open and "book:search" in bar.router.holds and "look" not in bar.router.holds
    key(app, pygame.K_ESCAPE)
    assert not bar.book_open and not bar.paused
    key(app, pygame.K_ESCAPE)
    assert bar.paused
    key(app, pygame.K_ESCAPE)
    key(app, pygame.K_f, pygame.KMOD_CTRL)
    press(app, (BOOK.centerx, BOOK.bottom + 2))  # a click outside it
    assert not bar.book_open


def test_only_an_unlocked_recipe_is_pinned_and_only_before_the_drink(new_app):
    app = new_app
    bar = open_bar(app)
    key(app, pygame.K_f, pygame.KMOD_CTRL)
    first = bar.visit.recipe_id
    assert bar.book.selected == first and bar.why_not(first) == "On the card now."
    click(app, "book:row:negroni")
    click(app, "book:pin")
    assert bar.visit.recipe_id == first and bar.book_open
    assert bar.why_not("negroni") == "Unlocks at level 3."
    key(app, pygame.K_UP)  # ↑/↓ move through the list
    assert bar.book.selected == bar.book.found()[bar.book.found().index("negroni") - 1]
    now = app.sim.sim_ns
    bar.visit.pick_bottle("gin")  # a drink started, in the open shaker
    bar.visit.aim("shaker", now)
    bar.visit.start_pour(now)
    bar.visit.end_pour(now + S // 10)
    assert bar.why_not("daiquiri") == app.t("bar.recipe_locked")


def test_filters_and_long_details_in_the_bar(new_app):
    app = new_app
    bar = open_bar(app)
    key(app, pygame.K_f, pygame.KMOD_CTRL)
    click(app, "book:chip:method:stir")
    click(app, "book:makeable")
    assert bar.book.found() == [] and bar.book.selected is None
    click(app, "book:clear")
    assert len(bar.book.found()) == len(app.catalogue.recipes)
    click(app, "book:row:dry_martini")
    for _ in range(20):  # Page Down as far as it goes, and no further
        key(app, pygame.K_PAGEDOWN)
    bar.draw(app.screen)
    most = bar.book.detail_scroll
    assert most > 0
    key(app, pygame.K_PAGEDOWN)
    bar.draw(app.screen)
    assert bar.book.detail_scroll == most
    app.frame([E(pygame.MOUSEMOTION, pos=bar.router.holds["book:pin"].midtop, rel=(0, 0),
                 buttons=(0, 0, 0))], 0)  # fmt: skip
    app.frame([E(pygame.MOUSEWHEEL, x=0, y=1, flipped=False, precise_x=0.0, precise_y=1.0)], 0)
    assert bar.book.detail_scroll == most - 40


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_book_fits_in_both_languages(new_app, lang):
    app = new_app
    bar = open_bar(app, lang)
    key(app, pygame.K_f, pygame.KMOD_CTRL)
    holds = {
        k: r for k, r in bar.router.holds.items() if k.startswith("book:") and k != "book:chat"
    }
    assert all(BOOK.contains(r) for r in holds.values())
    for (a, ra), (b, rb) in itertools.combinations(holds.items(), 2):
        assert not ra.colliderect(rb), (a, b)
    small, t = app.small_font, app.t
    for rid in app.catalogue.recipes:  # each name beside its tag in the list
        level = bar.book.book.locked(rid)
        tag = t("book.level", level=level) if level else t("book.on_card")
        assert small.size(bar.book.book.name(rid))[0] + small.size(tag)[0] + 28 <= LIST_W, rid
    bar.draw(app.screen)
