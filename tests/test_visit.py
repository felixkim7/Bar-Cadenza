"""T013: one offline visit (greeting, scripted replies, the drink, serving, reaction, talk
after serving, departure), saved once as a safe checkpoint, in ko and en, offline. The drink
is poured through the jigger since T014."""

import math
import socket

import pygame
import pytest
from conftest import click_away, glass_in_game, glass_on, pin_in_game, strain, strain_in_game

from bar_cadenza.app.main import load_catalogue
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.catalogue import Technique
from bar_cadenza.domain.encounter import (
    DrinkState,
    InvalidTransition,
    Outcome,
    Phase,
    Talk,
    VisitRecord,
)
from bar_cadenza.persistence.saves import load_save
from bar_cadenza.scenes.shell import Bar, MainMenu, Results
from bar_cadenza.systems.pouring import JIGGER_UL, POUR_RATE_UL_PER_S
from bar_cadenza.systems.progression import Progress, Unlocks
from bar_cadenza.systems.shaking import CAP_NS, STRAINER_NS
from bar_cadenza.systems.visit import (
    REPLY_DELAY_NS,
    SPEAK_NS,
    SPEAK_NS_PER_CHAR,
    Visit,
    script_for_shift,
)

MS = 1_000_000
S = 1_000 * MS
E = pygame.event.Event
MARGOT = "shift1-margot_hale"


@pytest.fixture(scope="module")
def catalogue():
    return load_catalogue(resource_root())


def new_visit(catalogue, lang="en", shift=1, glass=True, seat=0) -> Visit:
    """A visit of the night's guest in `seat` (0 Margot, 1 Theo, 2 Finn; T033); with `glass`,
    the recipe's glass is on the counter (D031)."""
    visit = Visit(catalogue, script_for_shift(catalogue, shift, seat=seat), shift, lang)
    return glass_on(visit) if glass else visit


def pour(visit, ingredient_id, amount_ul, now=0) -> int:
    """Pour exactly `amount_ul` through the jigger into the shaker; returns the time after."""
    while amount_ul > 0:
        part = min(amount_ul, JIGGER_UL)
        visit.pick_bottle(ingredient_id)
        visit.aim("jigger", now)
        visit.start_pour(now)
        now += part * S // POUR_RATE_UL_PER_S
        visit.end_pour(now)
        visit.finish_pour(now)
        visit.pick_jigger()
        visit.tip("shaker", now)
        amount_ul -= part
    return now


def shake(visit, now, seconds, at=(790, 500), serve=False) -> int:
    """Close the shaker if it is open (strainer, then cap: D029), hold it at `at` and shake
    it up and down, 3 strokes each way a second, at 60 fps; set it down (or serve). Returns
    the time after. Shaking time runs from the first turn to the last, so it is about
    0.17 s less than `seconds`."""
    if not visit.shaker_top.is_closed(now):
        assert visit.close_shaker(now)
        now += STRAINER_NS + CAP_NS
    assert visit.start_shake(now, at)
    frames = round(seconds * 60)
    for k in range(1, frames + 1):
        y = at[1] + 50 * math.sin(2 * math.pi * 3 * k / 60)
        visit.shake_move((at[0], y), now + k * S // 60)
    now += frames * S // 60
    if not serve:
        visit.end_shake(now)
    return now


def make(visit, recipe_id, now=0, ingredients=None, shake_s=3.5) -> Outcome:
    """Choose `recipe_id`, pour its first `ingredients` (default all) at their recipe
    volumes into the shaker, shake for `shake_s` seconds, strain it into the glass, then
    serve."""
    visit.choose_recipe(recipe_id)
    for item in visit.recipe.ingredients[:ingredients]:
        now = pour(visit, item.ingredient_id, item.volume_ul, now)
    if shake_s:
        now = shake(visit, now, shake_s)
    return visit.serve(strain(visit, now))


def talk(visit, now=0) -> str:
    """Say something and wait for her answer; returns her newest line."""
    visit.say("…", now)
    visit.update(now + REPLY_DELAY_NS)
    return visit.lines[-1].text


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_a_full_visit_plays_in_each_language(catalogue, lang):
    v = new_visit(catalogue, lang)
    script, say = v.script, lambda line: getattr(line, lang)
    assert [line.text for line in v.lines] == [say(v.guest.opening)]  # greeting and order
    assert v.encounter.phase is Phase.ORDERING and v.encounter.talk is Talk.AWAITING_PLAYER

    v.say("Long day?", 0)
    v.update(REPLY_DELAY_NS - 1)
    assert v.lines[-1].speaker == "you"  # replies take game time
    v.update(REPLY_DELAY_NS)
    assert v.lines[-1].text == say(script.before_serving[0])

    assert make(v, "bees_knees", now=2 * S) is Outcome.PLEASED
    assert v.lines[-1].text == say(script.reactions.pleased) and v.expression == "pleased"
    assert v.encounter.phase is Phase.VISITING
    actions = [e.action for e in v.drink.events]
    poured = [Technique.MEASURE, Technique.TRANSFER] * 3
    strained = [Technique.STRAIN] * 3  # each ingredient, shaker to glass (D031)
    assert actions == [*poured, Technique.SHAKE, *strained, Technique.SERVE]
    assert v.drink.additions == {i.ingredient_id: i.volume_ul for i in v.recipe.ingredients}

    after = [talk(v, 20 * S) for _ in script.after_serving]  # talk goes on after serving
    assert after == [say(line) for line in script.after_serving] and not v.gone
    assert talk(v, 30 * S) == say(script.lingering) and not v.gone  # her drink lasts (T022)
    finished = v.served_ns + script.drink_ms * MS
    assert talk(v, finished) == say(script.farewell) and v.gone  # then she says goodbye
    assert v.encounter.talk is Talk.CLOSED
    assert v.record == VisitRecord(
        MARGOT,
        1,
        "margot_hale",
        "bees_knees",
        Outcome.PLEASED,
        tuple(v.lines),
        tuple(v.facts),
        script.revealed,
        fact_lines=tuple(v.fact_lines.items()),  # T027
    )  # T023: both sides of the talk, in her language, and what she told
    assert v.record.lines[0].text == say(v.guest.opening) and v.record.facts[-1] == "margot_studio"

    authored = {say(line) for line in (*script.before_serving, *script.after_serving)}
    authored |= {say(script.farewell), say(script.reactions.pleased), say(v.guest.opening)}
    authored.add(say(script.lingering))
    assert {line.text for line in v.lines if line.speaker == "guest"} <= authored


@pytest.mark.parametrize(
    ("recipe_id", "ingredients", "shake_s", "outcome"),
    [
        ("gin_rickey", None, 0, Outcome.PLEASED),  # built, not stirred: a second right answer
        ("daiquiri", None, 3.5, Outcome.POOR_FIT),  # she asked for gin
        ("old_fashioned", None, 3.5, Outcome.POOR_FIT),
        ("bees_knees", 2, 3.5, Outcome.UNFINISHED),  # the honey is missing
        ("bees_knees", None, 3, Outcome.UNFINISHED),  # barely shaken: 2.83 s of strokes
    ],
)
def test_her_reaction_follows_the_drink(catalogue, recipe_id, ingredients, shake_s, outcome):
    v = new_visit(catalogue)
    assert make(v, recipe_id, ingredients=ingredients, shake_s=shake_s) is outcome
    mixed = v.mixed_ms(0)
    least = catalogue.balance.min_mix_ms
    assert mixed >= least if shake_s > 3 else mixed < least
    assert v.lines[-1].text == getattr(v.script.reactions, outcome.value).en
    mood = {Outcome.PLEASED: "pleased", Outcome.UNFINISHED: "concerned"}  # (T033)
    assert v.expression == mood.get(outcome, "disappointed")


def test_the_guest_speaks_listens_and_shows_concern_line_by_line(catalogue):
    """T033: the guest's sprite follows the talk: speaking while a line is said (at most
    SPEAK_NS), listening while the player types or a reply is due, a line telling a private
    fact said with concern, which stays until the next line."""
    v = Visit(catalogue, catalogue.visits["finn_dune_return"], 6, "en")
    now = min(max(len(v.lines[0].text) * SPEAK_NS_PER_CHAR, SPEAK_NS[0]), SPEAK_NS[1])
    assert v.face(0) == "speaking" and v.face(now - 1) == "speaking" and v.face(now) == "neutral"
    assert v.face(now, typing=True) == "thoughtful"  # listening
    v.say("Big week?", now)
    assert v.face(now) == "thoughtful"  # the reply on its way
    now += REPLY_DELAY_NS
    v.update(now)  # a line with no private fact
    assert (v.expression, v.face(now), v.face(now + SPEAK_NS[1])) == (
        "neutral",
        "speaking",
        "neutral",
    )
    now += SPEAK_NS[1]
    v.say("Oh?", now)
    now += REPLY_DELAY_NS
    v.update(now)
    assert v.facts == ["finn_maya_move"]
    assert v.face(now) == v.face(now + SPEAK_NS[1], typing=True) == "concerned"


def test_only_unlocked_recipes_are_offered_and_the_drink_is_one_per_visit(catalogue):
    unlocks = Unlocks(catalogue)
    v = glass_on(
        Visit(catalogue, script_for_shift(catalogue, 1), 1, "en", progress=Progress(unlocks, 1))
    )
    locked = {r for r, level in unlocks.recipes.items() if level > 1}
    assert locked and not locked & set(v.available) and "negroni" in locked
    with pytest.raises(ValueError):
        v.choose_recipe("negroni")  # locked: the book shows it, the card can't take it
    v.choose_recipe("gin_rickey")
    assert v.recipe_id == "gin_rickey"
    pour(v, "gin", 1_000)
    v.choose_recipe("daiquiri")  # the drink is started: the pin still changes (D057)
    v.choose_recipe("gin_rickey")
    v.pick_bottle("gin")
    v.aim("glass", 0)
    v.start_pour(0)
    v.end_pour(S // 20)  # a little straight into the glass, so there is something to serve
    now = shake(v, S, 4, serve=True)
    v.serve(now)  # serving sets the shaker down and records the shake
    assert v.drink.state is DrinkState.SERVED and not v.mixing
    shaken = v.drink.events[-2].shake
    assert v.mixed_ms(now) == shaken.active_ms > catalogue.balance.min_mix_ms
    assert v.shaker_top.is_closed(now)  # serving hands over the glass, nothing else (D031)
    after = [
        v.start_pour,
        lambda now: v.start_shake(now, (0, 0)),
        lambda now: v.start_stir("glass", now, (0, 0), (90, 0)),
        lambda now: v.pick_spoon(),
        v.serve,
        v.pick_bottle,
        lambda now: v.aim("glass", now),
        v.close_shaker,
        v.open_shaker,
        lambda now: v.pick_jigger(),
    ]
    for action in after:
        with pytest.raises(InvalidTransition):
            action(5 * S)


def test_the_jigger_is_not_tipped_into_the_shaker_while_its_top_is_on(catalogue):
    v = new_visit(catalogue)
    now = pour(v, "gin", 30_000)
    v.pick_bottle("gin")
    v.aim("jigger", now)
    v.start_pour(now)
    now += S
    v.end_pour(now)
    v.finish_pour(now)
    v.pick_jigger()
    assert v.close_shaker(now)
    closed = now + STRAINER_NS + CAP_NS
    for t in (now, closed):  # closing, then closed (D029)
        with pytest.raises(InvalidTransition):
            v.tip("shaker", t)
    assert v.open_shaker(closed)
    assert v.tip("shaker", closed + CAP_NS + STRAINER_NS) == POUR_RATE_UL_PER_S


def test_she_waits_for_her_drink_and_a_reply_after_she_left_is_dropped(catalogue):
    v = new_visit(catalogue)
    lines = [talk(v, i * 10 * S) for i in range(len(v.script.before_serving) + 2)]
    waiting = [v.script.waiting.en, *(x.en for x in v.guest.variants["waiting"])]
    assert lines[-2:] == waiting[:2]  # in turn, never the same twice in a row (T033C)
    v.say("Wait—", 100 * S)
    record = v.leave()  # closing the bar before her reply
    v.update(200 * S)
    assert v.lines[-1].text == v.script.farewell.en and v.gone
    assert record == VisitRecord(
        MARGOT,
        1,
        "margot_hale",
        None,
        Outcome.NOT_SERVED,
        tuple(v.lines),
        ("margot_team_lead", "margot_sews"),
        v.script.revealed,
        fact_lines=tuple(v.fact_lines.items()),  # T027
    )  # T023: her private savings are told only after serving


# --- in the game ---


def click(app, action):
    buttons = app.scene.buttons
    pos = buttons.rects()[[a for a, _ in buttons.items].index(action)].center
    app.frame(
        [E(pygame.MOUSEBUTTONDOWN, pos=pos, button=1), E(pygame.MOUSEBUTTONUP, pos=pos, button=1)],
        0,
    )


def send(app, message):
    """Type and send a message, then let 2 s of game time pass for her answer."""
    app.frame([E(pygame.TEXTINPUT, text=message), E(pygame.KEYDOWN, key=pygame.K_RETURN, mod=0)], 0)
    app.frame([], S)
    app.frame([], S)


def hold(app, pos, seconds, step=S):
    """Press at `pos`, let `seconds` of game time pass in frames of `step`, release."""
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=pos, button=1)], 0)
    for _ in range(round(seconds * S / step)):
        app.frame([], step)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=pos, button=1)], 0)


def press(app, name):
    if name.startswith("row:"):  # a card row: a recipe pinned first (D057)
        pin_in_game(app)
    hold(app, app.scene.router.holds[name].center, 0)


def shake_in_game(app, seconds, fps=60):
    """Close the shaker (strainer, then cap), hold it and move the pointer up and down, 3
    strokes each way a second."""
    click(app, "shaker")
    app.frame([], STRAINER_NS + CAP_NS)
    center = app.scene.mix_rect.center
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=center, button=1)], 0)
    for k in range(1, round(seconds * fps) + 1):
        y = center[1] + 50 * math.sin(2 * math.pi * 3 * k / fps)
        app.frame([E(pygame.MOUSEMOTION, pos=(center[0], round(y)))], S // fps)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=center, button=1)], 0)


def pour_in_game(app, ingredient_id, seconds):
    """Pick the bottle on the recipe card and the jigger, hold to pour, finish, then pick up
    the jigger and tip it into the shaker, and finish there too."""
    press(app, f"row:{ingredient_id}")
    press(app, "vessel:jigger")
    hold(app, app.scene.router.holds["pour"].center, seconds, step=S // 8)
    click_away(app)
    app.frame([], S // 2)  # the view zooms back out
    press(app, "vessel:jigger")
    press(app, "vessel:shaker")  # the view zooms in on the shaker while the jigger tips
    notice = app.scene.notice
    click_away(app)
    app.frame([], S // 2)
    return notice


@pytest.fixture
def offline(monkeypatch):
    """Any attempt to open a network connection fails the test."""

    def refuse(*args, **kwargs):
        raise AssertionError("the offline visit tried to use the network")

    monkeypatch.setattr(socket, "socket", refuse)


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_one_full_visit_in_the_game_offline_and_a_reload_at_its_checkpoint(new_app, offline, lang):
    app = new_app
    click(app, "new_game")
    click(app, lang)
    click(app, "open")
    bar = app.scene
    script = bar.visit.script
    assert bar.here and bar.visit.lines[0].text == getattr(bar.visit.guest.opening, lang)

    send(app, "긴 하루였나요?" if lang == "ko" else "Long day?")
    assert bar.visit.lines[-1].text == getattr(script.before_serving[0], lang)
    assert bar.visit.recipe_id is None  # the card waits for the player's pin (D057)
    bar._pin("bees_knees")  # pinned from the book
    app.frame([], 0)  # its card rows
    assert bar.visit.recipe_id == "bees_knees"
    for ingredient_id, seconds in [("gin", 3), ("lemon_juice", 1.125), ("honey_syrup", 1.125)]:
        assert pour_in_game(app, ingredient_id, seconds) == "bar.transferred"
    assert bar.visit.drink.additions == {
        "gin": 60_000,
        "lemon_juice": 22_500,
        "honey_syrup": 22_500,
    }
    shake_in_game(app, 3.5)
    assert bar.notice == "bar.shaken"
    click(app, "serve")
    assert bar.notice == "bar.no_glass" and not bar.visit.served
    glass_in_game(app)  # the coupe, from the work station's rack
    assert bar.visit.glass_id == "coupe" and bar.view == "bar"
    click(app, "serve")
    assert bar.notice == "bar.strain_first" and not bar.visit.served
    strain_in_game(app)
    click(app, "serve")
    assert bar.visit.outcome is Outcome.PLEASED and bar.notice == "bar.served"
    app.frame([], 0)  # draws the served glass label and her mood

    for _ in script.after_serving:  # talk after serving
        send(app, "…")
        assert bar.here
    send(app, "Good night")  # she is still drinking (T022)
    assert bar.here and bar.visit.lines[-1].text == getattr(script.lingering, lang)
    while bar.here:  # she finishes it, then goes at a pause in the talk
        app.frame([], S)
    assert bar.visit.finished(app.sim.sim_ns) and bar.visit.glass_id  # her glass stays
    assert bar.visit.lines[-1].text == getattr(script.farewell, lang)
    assert bar.notice == "bar.clear_first" and bar.save_notice == "save.done"
    assert load_save(app.save_path).visited == {MARGOT}
    click(app, "shaker")
    assert bar.notice == "bar.clear_first"  # nobody to make a drink for

    # Quit to the menu and reload: the finished visit is not replayed.
    app.frame([E(pygame.KEYDOWN, key=pygame.K_ESCAPE, mod=0)], 0)
    click_modal = app.scene.pause_buttons.rects()[2].center  # "Main menu"
    app.frame([E(pygame.MOUSEBUTTONDOWN, pos=click_modal, button=1)], 0)
    app.frame([E(pygame.MOUSEBUTTONUP, pos=click_modal, button=1)], 0)
    assert isinstance(app.scene, MainMenu)
    click(app, "continue")  # mid-night (T033): back at the bar for the night's next guest
    assert isinstance(app.scene, Bar) and app.session.visited == {MARGOT}
    assert app.scene.visit.guest.character_id == "theo_park"  # her visit is not replayed
    app.session.visited |= {"shift1-theo_park", "shift1-finn_dune"}  # as if they had been
    app.go(Bar(app))
    assert app.scene.visit is None and app.scene.notice == "bar.no_guest"
    app.frame(
        [E(pygame.TEXTINPUT, text="hello?"), E(pygame.KEYDOWN, key=pygame.K_RETURN, mod=0)], 0
    )
    assert app.scene.field.text == "hello?"  # nobody to hear it; the draft stays

    click(app, "close")
    assert isinstance(app.scene, Results) and load_save(app.save_path).shift == 2
    click(app, "next")
    click(app, "open")
    assert isinstance(app.scene, Bar)  # a new night: Margot first again (T033)
    assert app.scene.encounter.encounter_id == "shift2-margot_hale"


def test_leaving_mid_visit_saves_nothing_and_the_visit_starts_over(new_app):
    app = new_app
    click(app, "new_game")
    click(app, "en")
    click(app, "open")
    send(app, "Hello")
    pour_in_game(app, "gin", 1)
    app.frame([E(pygame.KEYDOWN, key=pygame.K_ESCAPE, mod=0)], 0)
    app.frame([E(pygame.KEYDOWN, key=pygame.K_DOWN, mod=0)] * 2, 0)
    app.frame([E(pygame.KEYDOWN, key=pygame.K_RETURN, mod=0)], 0)  # pause menu: Main menu
    click(app, "continue")
    assert load_save(app.save_path).visited == set()
    click(app, "open")
    visit = app.scene.visit
    assert len(visit.lines) == 1 and visit.drink is None  # back to her greeting
