"""T009/T013: the composed bar keeps tools clear of the panels and of each other, and its
text fits in ko and en."""

import itertools
from types import SimpleNamespace

import pygame
import pytest

from bar_cadenza.domain.catalogue import Preferences, Technique
from bar_cadenza.domain.encounter import Order, PreparationEvent, ShakeMetrics, StirMetrics
from bar_cadenza.domain.session import Session
from bar_cadenza.scenes.shell import (
    ARROW,
    CARD_VIEW,
    COLUMN_GAP,
    FIELD_RECT,
    LOOK_DOWN,
    LOOK_UP,
    PAD,
    PANELS,
    RECIPE_RECT,
    SCENE,
    SCROLL,
    SHAKE_AREA,
    SHAKE_METER,
    STAGE,
    STIR_METER,
    STIR_RING,
    TIN,
    TOOLS,
    TRANSCRIPT_RECT,
    TURN_LEFT,
    TURN_RIGHT,
    UP_SHIFT,
    Bar,
    _card_rows,
    _wrapped,
    recipe_lines,
)
from bar_cadenza.systems.evaluation import evaluate, targets
from bar_cadenza.systems.visit import STIRRED_IN
from bar_cadenza.ui.bar_view import SCREEN

FOCUS_MARKER = 24  # ButtonList draws its focus triangle inside this margin
E = pygame.event.Event
NOTICES = [
    "need_ingredient",
    "transferred",
    "jigger_picked",
    "pick_bottle",
    "spilled",
    "shaker_empty",
    "shaker_closed",
    "close_first",
    "not_shaken",
    "spoon_picked",
    "not_stirred",
    "stir_where",
    "nothing_to_stir",
    "pick_first",
    "served",
    "pin_first",
    "cleared",
    "clear_first",
    "already_served",
    "no_guest",
    "guest_left",
    "mood.pleased",
    "mood.disappointed",
]


def open_bar(app, lang):
    app.session = Session(language=lang)
    app.go(Bar(app))
    return app.scene


def assert_card_fits(lines):
    """The recipe card's rows, wrapped, fit its width (a longer card scrolls); a right-aligned
    amount never touches its row's name; the first line leaves room for the card's arrow."""
    for i, (font, _, text, _) in enumerate(lines):
        width = CARD_VIEW.w - (0 if i else ARROW + 8)
        for row in _card_rows(font, text, width):
            name, _, amount = row.partition("\t")
            gap = COLUMN_GAP if name and amount else 0
            assert font.size(name.rstrip())[0] + gap + font.size(amount)[0] <= width, row


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_the_served_card_fits_every_recipe(new_app, lang):
    """Once served, the card lists each ingredient's ml and how far over or under, plus the
    longest-named ingredient poured in by mistake, the total, the spill and how it was shaken
    or stirred, each row within the card's width; a name too long to sit beside its amount
    wraps above it, and the card scrolls."""
    app = new_app
    open_bar(app, lang)
    ingredients, small = app.catalogue.ingredients, app.small_font
    longest = sorted(ingredients, key=lambda i: -small.size(getattr(ingredients[i].name, lang))[0])
    metrics = ShakeMetrics(
        active_ms=999_900,
        strokes_up_down=9,
        strokes_front_back=9,
        reach_up_down=99,
        reach_front_back=99,
        circularity=1,
        levels=3,
        pattern="circular",
    )
    shaken, stirred = (  # a row each: how long and how hard (T015), or how many turns (T016)
        PreparationEvent(
            event_id="e1",
            action=Technique.SHAKE,
            start_ms=0,
            end_ms=999_900,
            intensity=1,
            shake=metrics,
        ),
        PreparationEvent(
            event_id="e2",
            action=Technique.STIR,
            start_ms=0,
            end_ms=999_900,
            rotations=999.9,
            stir=StirMetrics(active_ms=999_900, reversals=9),
        ),
    )
    muddled, blended = (  # and how many presses, how long blended (T017C)
        PreparationEvent(
            event_id="e3",
            action=Technique.MUDDLE,
            start_ms=0,
            end_ms=999_900,
            vessel_id="glass",
            presses=999,
        ),
        PreparationEvent(
            event_id="e4", action=Technique.BLEND, start_ms=0, end_ms=999_900, vessel_id="blender"
        ),
    )
    pieces = [i for i in longest if ingredients[i].category == "garnish"][:3] * 9  # dropped in
    order = Order(  # what she said rules out most drinks
        order_id="o",
        encounter_id="e",
        kind="recommendation",
        revealed=Preferences(
            likes=("savory",),
            dislikes=("bitter", "sweet", "strong", "sour"),
            favorite_spirits=("gin", "white_rum", "rye_whisky"),
        ),
    )
    for recipe in app.catalogue.recipes.values():
        used = [i.ingredient_id for i in recipe.ingredients]
        extra = next(i for i in longest if i not in used)
        for ul, mixed in itertools.product((99_900, 999_900), (shaken, stirred)):
            drink = SimpleNamespace(
                additions=dict.fromkeys([*used, extra], ul),
                spills={extra: ul},
                events=[mixed, muddled, blended],
                dropped=pieces,
                dilution_ul=ul,
                glass_id="highball",
                garnishes=["cocktail_cherry", "orange_twist"],
            )
            # and the evaluation's rows (T019), with as many findings as it gets
            evaluation = evaluate(app.catalogue, recipe, drink, order)
            visit = SimpleNamespace(
                served=True,
                recipe=recipe,
                drink=drink,
                order=order,
                targets=targets(recipe),
                evaluation=evaluation,
            )
            lines = recipe_lines(app, visit)
            assert_card_fits(lines)
            (row,) = [text for *_, text, iid in lines if iid == extra]
            ml = f"{ul / 1000:.1f}"
            assert row.endswith(f"\t{ml} (+{ml})")  # not in the recipe: all of it is over
            how = " · 100%" if mixed is shaken else f" · {app.t('bar.turns', n=999)}"
            assert any(text.endswith(how) for *_, text, _ in lines)
            assert len(evaluation.findings) >= 5 and lines[-1][2].endswith(
                f"\t-{evaluation.findings[-1].points}"
            )
            for font, _, text, _ in lines[-len(evaluation.findings) :]:  # each cost beside
                first, _, cost = _card_rows(font, text)[0].partition("\t")  # its text
                assert first.strip() and cost == text.partition("\t")[2]


def test_panels_buttons_and_typing_never_cover_a_tool(new_app):
    bar = open_bar(new_app, "en")
    ui = [TRANSCRIPT_RECT, RECIPE_RECT, FIELD_RECT, *bar.buttons.rects()]
    tools = {
        asset.asset_id: (asset, pygame.Rect(asset.hit).move(rect.topleft))
        for asset, rect in new_app.assets.placed(SCENE)
        if asset.asset_id in TOOLS
    }
    assert tools.keys() == TOOLS.keys()
    for asset, hit in tools.values():
        assert asset.layer == "props" and hit.collidelist(ui) == -1, asset.asset_id
    assert bar.mix_rect == tools[TIN][1]  # hold the open tin to shake
    assert bar.spoon_rect.collidelist(ui) == -1 and STAGE.contains(bar.spoon_rect)
    pressed = list(bar.tool_rects().items())  # a press on the counter is never ambiguous
    for i, (name, rect) in enumerate(pressed):
        later = [r for n, r in pressed[i + 1 :] if (name, n) != ("muddler", "spoon")]
        assert all(not rect.colliderect(r) for r in later), name  # the muddler's head first
    assert all(r.collidelist([RECIPE_RECT, FIELD_RECT]) == -1 for r in bar.buttons.rects())
    assert bar.vessel_rects()["glass"].collidelist(ui) == -1
    # The arrows (D030): each panel's inside it, shrunk or not; the look-down arrow and the
    # turning ones beside it (T017B) between the counter's tools and the field; none on
    # another, a tool or a button.
    for a in (LOOK_DOWN, TURN_LEFT, TURN_RIGHT):
        assert STAGE.contains(a) and a.bottom < FIELD_RECT.top
    for shrunk in (set(), set(PANELS)):
        bar.shrunk = shrunk
        arrows = [bar.arrow_rect(p) for p in PANELS] + [LOOK_DOWN, TURN_LEFT, TURN_RIGHT]
        for (p, a), r in zip(
            zip(PANELS, arrows), [bar.transcript_rect(), bar.recipe_rect(), bar.field_rect()]
        ):
            assert r.contains(a.inflate(8, 8)), p
        for i, a in enumerate(arrows):
            assert (
                a.collidelist([*arrows[i + 1 :], *bar.buttons.rects(), *bar.tool_rects().values()])
                == -1
            )
    # The shaker in hand stays between the panels, and its outline clear of the meter.
    assert STAGE.contains(SHAKE_AREA) and STAGE.contains(SHAKE_METER)
    assert SHAKE_METER.collidelist([*ui, SHAKE_AREA.inflate(8, 8)]) == -1
    # Stirring: the ring to circle on, around the zoomed vessel, and the meter stay between
    # the panels, above the typing field, clear of each other, for every glass.
    assert STAGE.contains(STIR_METER) and STIR_METER.collidelist(ui) == -1
    for recipe_id in bar.visit.available:
        bar.visit.recipe_id = recipe_id
        for vessel in STIRRED_IN:
            ring = pygame.Rect(0, 0, 2 * STIR_RING, 2 * STIR_RING)
            ring.center = bar.stir_centre(vessel)
            assert STAGE.contains(ring) and ring.collidelist([*ui, STIR_METER]) == -1


@pytest.mark.parametrize("vessel", ["jigger", "shaker", "mixing_glass", "glass"])
def test_the_pour_view_shows_its_vessel_and_bottle_between_the_panels(new_app, vessel):
    bar = open_bar(new_app, "en")
    for recipe_id in bar.visit.available:  # each glass
        bar.visit.recipe_id = recipe_id
        bar.focus, bar.zoom, bar.shown, bar.reach, bar.tilt = vessel, 1.0, "gin", 1.0, 1.0
        cam = bar.camera()
        assert cam.zoom == 2
        ui = [TRANSCRIPT_RECT, RECIPE_RECT, FIELD_RECT, *bar.buttons.rects()]
        on_screen = cam.rect(bar.vessel_rects()[vessel])
        assert on_screen.collidelist(ui) == -1 and SCREEN.contains(on_screen), recipe_id
        mouth, angle = bar.bottle_pose()
        assert angle == -130 and not any(r.collidepoint(cam.point(mouth)) for r in ui)


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_bar_text_fits_its_panels_in_both_languages(new_app, lang):
    app = new_app
    bar, small, t = open_bar(app, lang), app.small_font, app.t
    labels = [label for _, label in bar.buttons.items] + [t("bar.open_shaker")]  # D029
    for label in labels:
        assert small.size(label)[0] <= bar.buttons.width - 2 * FOCUS_MARKER, label
    assert small.get_linesize() <= bar.buttons.height
    beside = ARROW + 8  # a panel's arrow sits in its top-right corner (D030)
    assert small.size(t("bar.chat_hint"))[0] <= FIELD_RECT.width - 2 * 12 - beside
    assert app.font.size(t("bar.transcript"))[0] <= TRANSCRIPT_RECT.width - 2 * PAD - beside
    # The status plates sit under the look-up arrow at the work station.
    assert 38 + UP_SHIFT - small.size(t("bar.shift_time", time="99:59"))[1] - 4 > LOOK_UP.bottom

    bar.visit.available = list(app.catalogue.recipes)  # every recipe, locked ones too
    for recipe_id in [*app.catalogue.recipes, None]:
        if recipe_id:
            bar.visit.recipe_id = recipe_id
        assert_card_fits(recipe_lines(app, bar.visit if recipe_id else None))  # None: no guest

    name = bar.guest_name()
    longest = {"phase": "departing", "drink": "assembling", "talk": "response_available"}
    drinks = [getattr(r.name, lang) for r in app.catalogue.recipes.values()]
    stirred = t("bar.stirred", seconds="999.9", turns=t("bar.turns", n=999))
    styles = [
        " · ".join([t(f"bar.shake.{p}"), t("bar.shake.levels", n=3), t(f"bar.shake.{s}")])
        for p in ("front_back", "up_down", "diagonal", "circular")
        for s in ("gentle", "standard", "vigorous")
    ]
    # The developer's state line (F3) may run over the panels; it fits the screen.
    assert small.size(t("bar.state", **longest, input="text_entry"))[0] + 16 <= 1280
    tags = [  # one-line labels on plates across the top or above a tool, between the panels
        f"{t('bar.prop_shaker')} · {t('bar.hold.shake')} · {t('bar.shake_time', seconds='999.9')}",
        *(  # while shaking: every style, three levels, or how to shake (T015)
            f"{t('bar.shaking', seconds='999.9')} · {style}"
            for style in [*styles, t("bar.shake_hint")]
        ),
        *(  # with the spoon picked, a glass says how to stir it (T016)
            f"{name} · {t('bar.hold.stir')}"
            for name in [
                *(getattr(g.name, lang) for g in app.catalogue.glasses.values()),
                t("bar.prop_mixing_glass"),
            ]
        ),
        *(f"{t('bar.prop_spoon')} · {t(f'bar.spoon.{how}')}" for how in ("pick", "picked")),
        *(t("bar.served_glass", drink=drink) for drink in drinks),
    ]
    visit, pour_labels = bar.visit, []
    for vessel in ("jigger", "shaker", "mixing_glass", "glass"):  # the pour view's label
        for bottle in [*app.catalogue.ingredients, None]:
            visit.bottle, visit.target = bottle, vessel
            pour_labels.append(bar.pour_label())
    visit.bottle = visit.target = None
    tags += [
        bar.tool_label(name, 999_900_000_000)
        for name in ("jigger", "shaker", "mixing_glass", "glass", "spoon")
    ]
    assert all(small.size(text)[0] + 16 <= STAGE.width for text in tags), tags
    # Status lines sit between the conversation and the recipe card without covering them.
    gap = RECIPE_RECT.left - TRANSCRIPT_RECT.right
    status = [t("bar.shift_time", time="99:59"), t("save.done"), t("save.failed")]
    status += [t(f"bar.{k}", name=name, ml="999.9") for k in NOTICES] + pour_labels
    status += [t("bar.shaken", seconds="999.9", style=style) for style in styles]
    stirring = t("bar.stirring", seconds="999.9", turns=t("bar.turns", n=999))
    status += [stirred, stirring, t("bar.stir_hint")]  # T016
    assert all(small.size(text)[0] + 16 <= gap for text in status), status

    message = t(
        "bar.guest",
        name=name,
        text="오늘은 좀 긴 하루였어요, 그래도 여기 오니까 마음이 놓이네요. " * 3,
    )
    lines = _wrapped(small, message, TRANSCRIPT_RECT.width - 2 * PAD)
    assert len(lines) > 1 and all(
        small.size(line)[0] <= TRANSCRIPT_RECT.width - 2 * PAD for line in lines
    )


def test_a_long_card_scrolls_by_wheel_or_page_keys(new_app):
    """At 60% of its first width the card can run past its bottom (D030): the wheel over it,
    or Page Up/Down, scrolls it as far as its last row; only rows in view pick a bottle; a
    recipe pinned from the recipe book (T018) starts at the top."""
    app = new_app
    bar = open_bar(app, "en")
    bar.visit.available = list(app.catalogue.recipes)

    def bottom():
        font, *_, (_, y) = bar._recipe_layout()[-1]
        return y + font.get_linesize()

    def tallest(rid):
        bar.visit.recipe_id = rid
        return bottom()

    bar.visit.recipe_id = max(app.catalogue.recipes, key=tallest)
    app.frame([E(pygame.MOUSEMOTION, pos=CARD_VIEW.center, rel=(0, 0), buttons=(0, 0, 0))], 0)
    most = bottom() - CARD_VIEW.bottom
    assert most > SCROLL
    wheel = E(pygame.MOUSEWHEEL, x=0, y=-1, flipped=False, precise_x=0.0, precise_y=-1.0)
    app.frame([wheel], 0)
    assert bar.card_scroll == SCROLL
    app.frame([wheel] * 20, 0)
    assert bar.card_scroll == most and bottom() == CARD_VIEW.bottom  # no further than its end
    rows = [r for k, r in bar.router.holds.items() if k.startswith("row:")]
    assert rows and all(CARD_VIEW.top <= r.top and r.bottom <= CARD_VIEW.bottom for r in rows)
    bar.draw(app.screen)  # with its scroll bar
    up, down = (
        E(pygame.KEYDOWN, key=k, mod=0, unicode="", scancode=0)
        for k in (pygame.K_PAGEUP, pygame.K_PAGEDOWN)
    )
    app.frame([up] * 3, 0)  # the tallest card is more than a page
    assert bar.card_scroll == 0 and bar._recipe_layout()[0][4][1] == CARD_VIEW.top
    app.frame([down] * 3, 0)
    assert bar.card_scroll == most
    away = E(pygame.MOUSEMOTION, pos=FIELD_RECT.center, rel=(0, 0), buttons=(0, 0, 0))
    app.frame(
        [away, E(pygame.MOUSEWHEEL, x=0, y=1, flipped=False, precise_x=0.0, precise_y=1.0)], 0
    )
    assert bar.card_scroll == most  # the wheel elsewhere leaves it be
    bar._pin(next(r for r in ("daiquiri", "gin_rickey") if r != bar.visit.recipe_id))
    assert bar.card_scroll == 0
