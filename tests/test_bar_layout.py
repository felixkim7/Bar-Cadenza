"""T009/T013: the composed bar keeps tools clear of the panels, and its text fits in ko and en."""

import pygame
import pytest

from bar_cadenza.domain.session import Session
from bar_cadenza.scenes.shell import (
    FIELD_RECT,
    PAD,
    RECIPE_RECT,
    SCENE,
    TOOLS,
    TRANSCRIPT_RECT,
    Bar,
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
    assert bar.mix_rect == tools["prop_shaker_idle"][1]  # hold the shaker itself to mix
    assert all(r.collidelist([RECIPE_RECT, FIELD_RECT]) == -1 for r in bar.buttons.rects())
    assert bar.vessel_rects()["glass"].collidelist(ui) == -1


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
    for (_, label), rect in zip(bar.buttons.items, bar.buttons.rects()):
        assert small.size(label)[0] <= rect.width - 2 * FOCUS_MARKER, label
    assert small.size(t("bar.chat_hint"))[0] <= FIELD_RECT.width - 2 * 12
    assert app.font.size(t("bar.transcript"))[0] <= TRANSCRIPT_RECT.width - 2 * PAD

    width = RECIPE_RECT.width - 2 * PAD
    bar.visit.available = list(app.catalogue.recipes)  # every recipe, locked ones too
    for recipe_id in [*app.catalogue.recipes, None]:
        if recipe_id:
            bar.visit.recipe_id = recipe_id
        lines = recipe_lines(app, bar.visit if recipe_id else None)  # None: no guest tonight
        rows = [(font, _wrapped(font, text, width)) for font, _, text, _ in lines]
        height = sum(font.get_linesize() * len(lines) for font, lines in rows)
        assert height <= RECIPE_RECT.height - 2 * PAD, recipe_id
        assert all(font.size(line)[0] <= width for font, lines in rows for line in lines)

    name = bar.guest_name()
    longest = {"phase": "departing", "drink": "assembling", "talk": "response_available"}
    drinks = [getattr(r.name, lang) for r in app.catalogue.recipes.values()]
    tags = [  # one-line labels on plates across the top or above a tool
        t("bar.state", **longest, input="text_entry"),
        *(
            f"{t('bar.prop_shaker')} · {t(f'bar.hold.{m}')} · {t('bar.mixed', seconds='999.9')}"
            for m in ("shake", "stir")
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
    assert all(small.size(text)[0] + 16 <= 1280 for text in tags)
    # Status lines sit between the conversation and the recipe card without covering them.
    gap = RECIPE_RECT.left - TRANSCRIPT_RECT.right
    status = [t("bar.shift_time", time="99:59"), t("save.done"), t("save.failed")]
    status += [t(f"bar.{k}", name=name) for k in NOTICES] + pour_labels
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
