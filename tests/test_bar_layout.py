"""T009/T013: the composed bar keeps tools clear of the panels, and its text fits in ko and en."""

from types import SimpleNamespace

import pygame
import pytest

from bar_cadenza.domain.catalogue import Technique
from bar_cadenza.domain.encounter import PreparationEvent, ShakeMetrics
from bar_cadenza.domain.session import Session
from bar_cadenza.scenes.shell import (
    COLUMN_GAP,
    FIELD_RECT,
    PAD,
    RECIPE_RECT,
    SCENE,
    SHAKE_AREA,
    SHAKE_METER,
    STAGE,
    TIN,
    TOOLS,
    TRANSCRIPT_RECT,
    Bar,
    _card_rows,
    _wrapped,
    recipe_lines,
)
from bar_cadenza.ui.bar_view import SCREEN

FOCUS_MARKER = 40  # ButtonList draws its focus triangle inside this margin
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
    "served",
    "recipe_locked",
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


def assert_card_fits(lines, height=True):
    """The recipe card's rows, wrapped, fit inside it; a right-aligned amount never touches
    its row's name."""
    width = RECIPE_RECT.width - 2 * PAD
    rows = [(font, _card_rows(font, text)) for font, _, text, _ in lines]
    if height:
        total = sum(font.get_linesize() * len(wrapped) for font, wrapped in rows)
        assert total <= RECIPE_RECT.height - 2 * PAD, lines[0][2]
    for font, wrapped in rows:
        for row in wrapped:
            name, _, amount = row.partition("\t")
            gap = COLUMN_GAP if amount else 0
            assert font.size(name)[0] + gap + font.size(amount)[0] <= width, row


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_the_served_card_fits_every_recipe(new_app, lang):
    """Once served, the card lists each ingredient's ml and how far over or under, plus the
    longest-named ingredient poured in by mistake, the total and the spill. At up to 99.9 ml
    each it fits on one row apiece; at 999.9 ml long names wrap beside their amount."""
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
    mixed = [  # shaken (a row, T015) and stirred (its row comes with T016)
        PreparationEvent(
            event_id="e1",
            action=Technique.SHAKE,
            start_ms=0,
            end_ms=999_900,
            intensity=1,
            shake=metrics,
        ),
        PreparationEvent(event_id="e2", action=Technique.STIR, start_ms=0, end_ms=999_900),
    ]
    for recipe in app.catalogue.recipes.values():
        used = [i.ingredient_id for i in recipe.ingredients]
        extra = next(i for i in longest if i not in used)
        for ul in (99_900, 999_900):
            drink = SimpleNamespace(
                additions=dict.fromkeys([*used, extra], ul), spills={extra: ul}, events=mixed
            )
            lines = recipe_lines(app, SimpleNamespace(served=True, recipe=recipe, drink=drink))
            assert_card_fits(lines, height=ul < 100_000)
            (row,) = [text for *_, text, iid in lines if iid == extra]
            ml = f"{ul / 1000:.1f}"
            assert row.endswith(f"\t{ml} (+{ml})")  # not in the recipe: all of it is over
            assert lines[-1][2].endswith(" · 100%")  # shaken: how long and how hard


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
    assert all(r.collidelist([RECIPE_RECT, FIELD_RECT]) == -1 for r in bar.buttons.rects())
    assert bar.vessel_rects()["glass"].collidelist(ui) == -1
    # The shaker in hand stays between the panels, and its outline clear of the meter.
    assert STAGE.contains(SHAKE_AREA) and STAGE.contains(SHAKE_METER)
    assert SHAKE_METER.collidelist([*ui, SHAKE_AREA.inflate(8, 8)]) == -1


@pytest.mark.parametrize("vessel", ["jigger", "shaker", "glass"])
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
    assert small.size(t("bar.chat_hint"))[0] <= FIELD_RECT.width - 2 * 12
    assert app.font.size(t("bar.transcript"))[0] <= TRANSCRIPT_RECT.width - 2 * PAD

    bar.visit.available = list(app.catalogue.recipes)  # every recipe, locked ones too
    for recipe_id in [*app.catalogue.recipes, None]:
        if recipe_id:
            bar.visit.recipe_id = recipe_id
        assert_card_fits(recipe_lines(app, bar.visit if recipe_id else None))  # None: no guest

    name = bar.guest_name()
    longest = {"phase": "departing", "drink": "assembling", "talk": "response_available"}
    drinks = [getattr(r.name, lang) for r in app.catalogue.recipes.values()]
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
        *(
            f"{getattr(g.name, lang)} · {t('bar.hold.stir')} · {t('bar.stirred', seconds='999.9')}"
            for g in app.catalogue.glasses.values()
        ),
        *(t("bar.served_glass", drink=drink) for drink in drinks),
    ]
    visit, pour_labels = bar.visit, []
    for vessel in ("jigger", "shaker", "glass"):  # the pour view's label, any bottle or none
        for bottle in [*app.catalogue.ingredients, None]:
            visit.bottle, visit.target = bottle, vessel
            pour_labels.append(bar.pour_label())
    visit.bottle = visit.target = None
    tags += [bar.tool_label(name, 999_900_000_000) for name in ("jigger", "shaker", "glass")]
    assert all(small.size(text)[0] + 16 <= STAGE.width for text in tags), tags
    # Status lines sit between the conversation and the recipe card without covering them.
    gap = RECIPE_RECT.left - TRANSCRIPT_RECT.right
    status = [t("bar.shift_time", time="99:59"), t("save.done"), t("save.failed")]
    status += [t(f"bar.{k}", name=name, ml="999.9") for k in NOTICES] + pour_labels
    status += [t("bar.shaken", seconds="999.9", style=style) for style in styles]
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
