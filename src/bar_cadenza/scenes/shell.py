"""Application shell scenes (T006). Pre-shift prepares the night; the end of the night shows
its summary and each guest's feedback (T030, T033). The bar is composed from the asset manifest (T009), plays one offline
visit (T013) and has the pour view (T014), shaking (T015), stirring (T016), the work station,
ice and straining (T017), and muddling, blending and cocktail picks (T017C).

A scene has handle(event) and draw(screen); it switches scenes with app.go(...).
"""

from __future__ import annotations

import logging
import math
import random
import threading
from collections import Counter
from dataclasses import replace
from functools import lru_cache
from typing import TYPE_CHECKING, NamedTuple

import pygame

from bar_cadenza.ai.client import (
    FINAL,
    LASTING,
    accept,
    build_request,
    check_code,
    reason,
    save_code,
)
from bar_cadenza.ai.dialogue import AIError, DialogueReply, DialogueRequest
from bar_cadenza.ai.jobs import JobRequest, JobResult
from bar_cadenza.app.audio import KINDS, STEPS
from bar_cadenza.app.clock import NS_PER_S
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.catalogue import Technique
from bar_cadenza.domain.encounter import (
    DrinkState,
    Encounter,
    InvalidTransition,
    ShakeMetrics,
    Talk,
    VisitRecord,
)
from bar_cadenza.systems.economy import dollars, pour_from
from bar_cadenza.systems.economy import low as low_stock
from bar_cadenza.systems.economy import name as item_name
from bar_cadenza.systems.evaluation import Finding
from bar_cadenza.systems.ice import ICE_KINDS, ICE_UL, ICED, WATER
from bar_cadenza.systems.pouring import Pour
from bar_cadenza.systems.progression import band, bond, level_for, shake_style
from bar_cadenza.systems.progression import stage as stage_at
from bar_cadenza.systems.rapport import not_judged
from bar_cadenza.systems.recipe_book import RecipeBook
from bar_cadenza.systems.shaking import MIN_TRAVEL, style
from bar_cadenza.systems.stirring import DEAD_ZONE, FULL_SPEED
from bar_cadenza.systems.visit import (
    DROPPED_IN,
    MUDDLED_IN,
    NS_PER_MS,
    ON_A_PICK,
    RIMS,
    STIRRED_IN,
    STRAINED_FROM,
    Locked,
    OutOfStock,
    Visit,
    next_guest,
    script_for,
)
from bar_cadenza.ui.bar_view import (
    SCREEN,
    ZOOM,
    Camera,
    blit_tilted,
    brim,
    draw_liquid,
    draw_puddle,
    ease,
    filled_rows,
    liquid_rows,
    mixed_color,
    puddle_width,
    shade,
    share_below,
    view_rect,
    wet_fraction,
)
from bar_cadenza.ui.buttons import ButtonList
from bar_cadenza.ui.fonts import load_font
from bar_cadenza.ui.input_router import InputRouter
from bar_cadenza.ui.palette import (
    BALSAMICO,
    BRASS,
    BURNT_COFFEE,
    CHAMPAGNE,
    COGNAC,
    DARK_BRASS,
    GOLD,
    HONEY_GARLIC,
    IVORY,
    PARCHMENT,
    WALNUT,
    WARM_GREY,
    WHISKEY_SOUR,
)
from bar_cadenza.ui.recipe_book import BOOK, BookView, _fit, shake_part, shake_text
from bar_cadenza.ui.shaker_swing import Swing
from bar_cadenza.ui.text_input import TextField, draw_field, wrap_spans

if TYPE_CHECKING:
    from bar_cadenza.app.assets import Asset
    from bar_cadenza.app.main import App
    from bar_cadenza.systems.results import Result

log = logging.getLogger(__name__)
# How long a returning guest waits outside for the AI's greeting before the written one (T033C).
GREETING_WAIT_NS = 8 * 1_000 * NS_PER_MS
CENTER_X = 640
PAUSE_EVENTS = {pygame.WINDOWFOCUSLOST, pygame.WINDOWMINIMIZED}  # D022: unseen → paused

# Bar layout (T009, UI_DESIGN baseline): guest in the middle, tools on the work surface,
# conversation on the left, recipe and actions on the right, typing over the cabinets.
SCENE = "bar"  # assets/manifest.json
SHAKER = "prop_shaker_idle"  # the whole shaker, in hand while shaking
TIN = "prop_shaker_tin_idle"  # on the counter: the tin, poured into while open
STRAINER, CAP = "prop_shaker_strainer_idle", "prop_shaker_cap_idle"  # beside it, or on it
SHAKER_PARTS = (TIN, STRAINER, CAP)
# The top going on (D029), measured from the art: the strainer's skirt covers the tin's rim,
# the cap covers the strainer's neck; a part rises over the others on its way.
STRAINER_SEAT = 14  # px below the tin's top: where the strainer's bottom sits
CAP_SEAT = 30  # px above the strainer's bottom: where the cap's bottom sits
PART_LIFT = 40
JIGGER = "prop_jigger_idle"
MIXING_GLASS = "prop_mixing_glass_idle"
HOLDER, SPOON = "prop_spoon_holder_idle", "prop_bar_spoon_idle"  # the spoon is drawn in code
TOOLS = {  # interactable props and their name keys; only these get hover feedback
    JIGGER: "bar.prop_jigger",
    TIN: "bar.prop_shaker",
    MIXING_GLASS: "bar.prop_mixing_glass",
    HOLDER: "bar.prop_spoon",
}
# Muddling, blending and cocktail picks (T017C, D033; the user's art, 2026-12-02). The muddler
# leans in the spoon holder the other way from the spoon; its art lies at MUDDLER_AXIS degrees,
# its pivot the toothed end. The blender stands at the back of the counter's right end, behind
# the bottles fetched there (pressed after them); its jar is the art's top JAR_H px, lifted off
# the base to pour. Picks rest in the garnish tray's last half compartment.
MUDDLER, MUDDLER_AXIS, MUDDLER_LEAN = "prop_muddler_idle", 48, 8  # degrees
MUDDLER_LEN, MUDDLER_W = 164, 12  # px along it and across it: where it is pressed
BLENDER, BLENDER_AT, JAR_H = "prop_blender_idle", (990, 552), 163
BLEND_SPIN = 4 * math.pi / 1e9  # rad/ns: its slush whirls round while it runs
PICK_ART = {"ball": "prop_cocktail_pick_ball_idle", "ring": "prop_cocktail_pick_ring_idle"}
PICK_LEAN = 30  # degrees: in the glass it leans on the rim
ON_PICK = (0.2, 0.33, 0.46)  # where each garnish on it sits, from its top along it
PIECE = 0.7  # a dropped piece, × its garnish's size
RIM_BAND = 0.3  # a garnish clicked on the glass's top band goes on the rim; lower, into it
VESSEL_ART = {"jigger": JIGGER, "shaker": TIN, "mixing_glass": MIXING_GLASS, "blender": BLENDER}
PAD = 14
FRAME = 6  # the panels' walnut frame, as the recipe book's (D058)
CHAT_ALPHA = 215  # the conversation's walnut page: the room shows through (D058)
YOU = GOLD  # the player's lines on it; the guest's in ivory, as the book's list
COLUMN_GAP = 8  # between a recipe card row's name and its right-aligned amount
TRANSCRIPT_RECT = pygame.Rect(16, 44, 340, 548)
RECIPE_RECT = pygame.Rect(1060, 44, 204, 332)  # 60% of its first width, at the right edge
CARD_VIEW = RECIPE_RECT.inflate(-2 * PAD, -2 * PAD)  # its rows; a longer card scrolls (D030)
SCROLL = 40  # px the recipe card scrolls per mouse-wheel notch
CHAT_ROWS = 3  # rows the conversation scrolls back per notch (T021)
FIELD_RECT = pygame.Rect(CENTER_X - 514, 604, 1028, 108)  # centered (D058)
STAGE = pygame.Rect(TRANSCRIPT_RECT.right, 0, RECIPE_RECT.left - TRANSCRIPT_RECT.right, 720)
# The results screen (T030): the drink at the left, the conversation at the right, the bill
# across under them (T031), the save's notice and the buttons in a row at the bottom.
DRINK_PANEL = pygame.Rect(40, 140, 470, 374)
TALK_PANEL = pygame.Rect(530, 140, 710, 374)
BILL = pygame.Rect(40, 524, 1200, 60)
RESULT_PAD = 18
RESULT_BUTTONS_TOP = 636
SUMMARY = DRINK_PANEL.union(TALK_PANEL)  # the night's summary (T033)
SUMMARY_COLUMNS = (0, 172, 524, 816)  # guest, drink, talk, relationship; the XP at the right


def result_width(panel: pygame.Rect) -> int:
    """A results panel's text width: inside its padding, left of its scroll arrows."""
    return panel.w - 2 * RESULT_PAD - 36


MENU = "menu"  # assets/manifest.json: the menus' painting
MENU_DIM = (110, 110, 110)  # multiplies it by ~43%: its text reads over the lamps
ROOM_DIM = (200, 200, 200)  # multiply the room by ~78% so the guest and tools read first
# Shaking (T015, B016): picked up, the point the shaker was grabbed by stays under the pointer,
# anywhere in SHAKE_AREA; set down, it goes back over the tin.
SHAKE_AREA = pygame.Rect(372, 150, 520, 430)  # between the panels, down to the counter
SHAKE_NS = 250_000_000  # to go back down
SHAKE_METER = pygame.Rect(900, 470, 10, 108)  # how hard, past the shaker's reach (code-drawn UI)
GLASS_AT = (692, 580)  # the chosen glass stands on the counter in front of the guest
GAUGE = pygame.Rect(636, 510, 10, 70)  # the jigger's fill level, beside it (code-drawn UI)
COUNTER_Y = 578  # the work surface the props stand on
# The pour view (T014, B015). Times are game time.
POUR_ANCHOR = (640, 330)  # the vessel's rim shows here: between the panels, above the field
ZOOM_NS = 300_000_000
REACH_NS = 300_000_000  # the bottle comes over
TILT_NS = 200_000_000  # and tilts while held; the pour itself starts at the press (B015)
POUR_ANGLE = 130  # degrees clockwise: the mouth points down at the rim
POUR_LIFT = 26  # the mouth's height above the rim
STREAM_FROM = 0.6  # the stream shows once the bottle is this far tilted
DEFAULT_LIQUID = "#e8ecee"  # an ingredient without a colour (code-drawn liquid, D028)
TIP_HOLD_NS = 150_000_000  # a tipped jigger empties while held over the rim
TIP_NS = 2 * (REACH_NS + TILT_NS) + TIP_HOLD_NS  # comes over, tips, empties, goes back
VESSELS = ("jigger", "shaker", "mixing_glass", "glass", "blender")
TAPER_NS = 500_000_000  # overflow stops running down this long after the spilling stops
# Stirring (T016, B017): the bar spoon leans in its holder; picked, it rises out of it; held in
# a vessel, it comes over in an arc and its bowl goes round inside with the pointer, seen from
# the side; let go, it goes back. The view zooms in on the vessel while stirring.
SPOON_LEAN = 10  # degrees: in its holder it leans on the rim, away from the bottles
SPOON_LIFT = 24  # px: picked, it rises out of its holder
SPOON_ARC = 130  # px: it rises over the rims on its way
SPOON_NS = 300_000_000  # to come over, or go back
LIFT_NS = 150_000_000  # to rise when picked
BOWL = 7  # px: half the bowl's width; it goes round this far inside the vessel's wall
STIR_RING = 110  # px on screen: the guide ring around the stirred vessel
STIR_METER = pygame.Rect(890, 250, 10, 160)  # on screen: how fast it goes round
# Views and panels (D030; code-drawn UI): the work station is below the counter, in the same
# view, so tilting down moves the view down; each panel shrinks to a strip with its arrow.
WELL = "well"  # assets/manifest.json: the work station under the bar top
WELL_BG = "bg_well"  # its painting
VIEW_NS = 250_000_000  # to tilt down, or back up
LOOK_DOWN = pygame.Rect(CENTER_X - 14, 586, 28, 16)  # the counter: tilt down (or the ↓ key)
LOOK_UP = pygame.Rect(CENTER_X - 14, 4, 28, 16)  # the work station: back up (or the ↑ key)
UP_SHIFT = 22  # the status plates sit this much lower at the work station, under LOOK_UP
PANELS = ("transcript", "recipe", "field")
AI_CHOICES = ("retry", "script", "offline")  # after a failed reply (T026), top to bottom
MAX_CODE = 64  # characters of a pasted playtest code
ARROW = 22  # px: a panel's shrink/expand arrow, in its top-right corner
TAB_W = ARROW + 16  # the conversation and recipe card shrink sideways to a tab this wide
# Ice (T017, D031). The ice well's compartments at the work station, in its scene, measured
# from the user's painting (bg_well); the user's ice art is heaped in them over it.
WELL_SPOTS = {
    "big": pygame.Rect(348, 215, 192, 106),
    "small": pygame.Rect(548, 215, 190, 106),
    "crushed": pygame.Rect(744, 215, 186, 106),
}
SCOOP, TONGS = "prop_ice_scoop_idle", "prop_ice_tongs_idle"
ICE_TOOL = {"big": TONGS, "small": SCOOP, "crushed": SCOOP}
ICE_ART = {
    "big": ("prop_ice_cube_big",),
    "small": ("prop_ice_cube_small_1", "prop_ice_cube_small_2", "prop_ice_cube_small_3"),
    "crushed": ("prop_ice_crushed",),
}
CUBES = {"big": 1, "small": 4, "crushed": 0}  # cubes drawn per piece of ICE_UL
ICE_CELL = {
    "big": 34,
    "small": 17,
}  # a cube's visible size: the layout's step (its art has margins)
TOOL_TILT = 50  # degrees: the scoop or tongs tip their left end down into the vessel
# The ice the scoop or tongs carry: each piece's place from the tool's pivot (its working
# end), in display px, unrotated. Tipped, they leave it in this order, the first at the hold's
# start, and fall onto their place in the vessel. As many cubes as CUBES; crushed ice in clumps.
CARRIED = {
    "big": ((15, 0),),  # gripped between the tongs' jaws
    "small": ((12, -5), (28, -7), (44, -6), (22, -16)),  # heaped in the scoop's bowl
    "crushed": ((12, -4), (24, -7), (36, -7), (48, -5), (30, -13)),
}
ICE_FALL_NS = 250_000_000  # a piece's fall from the tool to its place
ICE_ARC, HOVER = 110, 24  # px: the tool rises over the counter's props, then hovers over the rim
CLUMP = 14  # px: a clump of crushed ice, cut round from its texture
ICE_DRAG, SPIN_LAG_NS = 0.6, 600_000_000  # stirred ice goes round slower than the spoon; coasts
# In hand, the scoop or tongs is held by its handle under the pointer (TOOL_GRIP), and its end
# that carries the ice picks the vessel clicked or pointed at (TOOL_TIP, about CARRIED; user,
# 2026-12-01). Both in its display px.
TOOL_GRIP = {SCOOP: (97, 57), TONGS: (98, 59)}
TOOL_TIP = {SCOOP: (30, 45), TONGS: (18, 59)}
# At the work station the scoop and tongs rest on the drip grate in front of the ice well
# (where their anchor rests), and its ice is heaped bigger: the painting is closer than the bar.
WELL_TOOLS = {TONGS: (445, 422), SCOOP: (868, 422)}
WELL_SCALE = 1.5  # the well's ice and tools, × their size at the bar
JULEP = "prop_julep_strainer_idle"  # the mixing glass's strainer (D031)
STRAIN_ART = {"shaker": TIN, "mixing_glass": MIXING_GLASS, "blender": BLENDER}  # tilted
CLICK_NS = 300_000_000  # a press on the closed shaker let go sooner, unshaken, is a click
# Garnishes and glasses at the work station (T017 round 2, D031), in its scene, measured from
# the user's painting (bg_well): its six compartments along the top, each split in two (T017C),
# hold the garnishes in catalogue order, a few pieces heaped in each half, and the cocktail
# picks in the last half; one kept in a jar (cherries, olives, Tajín) comes only from its jar
# (T017B round 4). Its bottom row of eight bins holds the speed rack (T017B; from the second:
# the first is under the conversation), its last two the rack of rocks and highball glasses
# (all the glasses are in the fridge too, kept cold; D030).
# ponytail: eleven garnishes and two rack glasses fit; more need the painting's layout.
GARNISH_SPOTS = [pygame.Rect(362 + i // 2 * 93 + i % 2 * 44, 120, 44, 70) for i in range(12)]
PICK_SPOTS = {  # the last half: ball picks, then ring picks
    k: pygame.Rect(GARNISH_SPOTS[-1].x + i * 22, 120, 22, 70) for i, k in enumerate(PICK_ART)
}
GARNISH_PIECES, GARNISH_PIECE = 7, 0.7  # pieces heaped in each, × its half compartment
RIM_THICK = 1.6  # × the strip's own proportion at the rim's width, to read at its size
GLASS_SPOTS = [pygame.Rect(round(317 + i * 80.6), 405, 80, 150) for i in (6, 7)]
RACK_GLASSES = ("rocks", "highball")
GLASS_FLOOR = 530  # the bins' floor, where the glasses stand
# T017B (D030): turning round to the back bar, and the speed rack and the two fridges at the
# work station. Each place's shelves are (left x, right x, the bottles' base y) in its own
# view; a shelf's bottles are spaced evenly along it, in catalogue order
# (content/catalog/bottles.json). The back bar is the user's painting, two screens wide: each
# half has three shelves split by a pillar, and its bottles stand from end to end of each
# section (round 5), behind the panels, which fold; the bottom shelf's right section stops
# short of the buttons under the recipe card, which do not. Each fridge is its own painting.
BACK, FRIDGE = "back_bar", "fridge"  # a manifest scene; the view inside either fridge
LEFT_FRIDGE, RIGHT_FRIDGE = "left_fridge", "right_fridge"  # bottles.json places, scenes
FRIDGE_SIDE = {LEFT_FRIDGE: -1, RIGHT_FRIDGE: 1}  # which way from the work station
SLOTS = 3  # turning round: the front, the back bar's left half, its right half, round again
TURN_NS = 300_000_000  # to turn one screen's width
TURN_LEFT = pygame.Rect(CENTER_X - 50, 586, 28, 16)  # or Ctrl+←, at the counter or the work
TURN_RIGHT = pygame.Rect(CENTER_X + 22, 586, 28, 16)  # station; in a fridge, back out of it
SHELF_SPANS = {
    BACK: [
        (left + half, right + half, base)
        for half in (0, 1280)
        for base in (215, 371, 534)  # the painting's shelves, top to bottom
        for left, right in ((56, 602), (676, 1044 if base == 534 else 1222))  # by its pillar
    ],
    "speed_rack": [(317 + 80.6, 317 + 6 * 80.6, 545)],  # bins 2-6 (the first is under a panel)
    # the paintings' wire shelves, from their inner wall left of the transcript's edge
    LEFT_FRIDGE: [(376, 990, 255), (376, 990, 405), (376, 990, 557)],
    RIGHT_FRIDGE: [(376, 1016, 255)],  # its lower two hold the glasses
}
# × their size on the counter; the tallest bottle fits under the shelf (or light) above
SHELF_SCALE = {BACK: 0.7, "speed_rack": 1.0, LEFT_FRIDGE: 0.6, RIGHT_FRIDGE: 0.6}
RACK_FRONT = pygame.Rect(300, 533, 680, 36)  # the bins' front, cut from the painting: over
FRIDGE_DOORS = {  # their bottles. The fridges either side, there, opened by a click on them
    LEFT_FRIDGE: pygame.Rect(15, 160, 270, 425),
    RIGHT_FRIDGE: pygame.Rect(995, 160, 270, 425),
}
# every glass and cup, kept cold in the right fridge at its bottles' scale, in catalogue order
# (glassware.json): the first half (stemmed and footed) on the upper shelf, the rest below
FRIDGE_GLASS_SHELVES = [(376, 1016, 405), (376, 1016, 557)]
# A bottle fetched to the counter (T017B round 4): an alcohol stands where the house gin
# did, between the spoon and the mixing glass (the one there goes back); anything else
# beside the shaker's cap, where the lemon juice and honey syrup did, side by side from the
# left, the longest there going back when there is no room.
ALCOHOL = ("spirit", "liqueur", "wine")  # ingredient categories
SPIRIT_AT = (480, COUNTER_Y - 4)
OTHERS_SPAN = (924, 1056, COUNTER_Y)  # (left x, right x, base y)
OTHERS_GAP = 4
# Sound (T042, B028): shaking and stirring are heard while the pointer keeps moving; a press on
# one of these holds (or a button) clicks.
MOVING_NS = 200_000_000
PLATES = ("panel", "chat", "ai", "book", "look", "side")


def _toward(value: float, on: bool, dt: int, duration: int) -> float:
    """Move a 0..1 motion toward 1 (on) or 0, landing exactly on the ends."""
    value += dt / duration if on else -dt / duration
    return 1.0 if value > 1 - 1e-9 else 0.0 if value < 1e-9 else value


def _part(t: int, start: int, duration: int) -> float:
    return min(max((t - start) / duration, 0.0), 1.0)


@lru_cache(maxsize=64)
def _clump(tile: pygame.Surface, size: int, k: int) -> pygame.Surface:
    """A round clump of crushed ice, cut from its texture (the k-th place in it)."""
    clump = pygame.Surface((size, size), pygame.SRCALPHA)
    pygame.draw.ellipse(clump, (255, 255, 255), clump.get_rect())
    room = max(tile.get_width() - size, 1)
    clump.blit(tile, (-(k * 37 % room), -(k * 53 % room)), special_flags=pygame.BLEND_RGBA_MULT)
    return clump


@lru_cache(maxsize=None)
def _fitted(image: pygame.Surface, w: int, h: int) -> pygame.Surface:
    """`image` shrunk to fit w×h (never enlarged); kept, since its image is the cache's."""
    k = min(1, w / image.get_width(), h / image.get_height())
    return pygame.transform.smoothscale_by(image, k) if k < 1 else image


def _hit(asset: Asset, rect: pygame.Rect) -> pygame.Rect:
    """Where `asset`, drawn at `rect` (its display size), is pressed."""
    return pygame.Rect(asset.hit or (0, 0, *asset.display)).move(rect.topleft)


def _packed(
    here, span, scale: float, ends=False, bins=False
) -> dict[str, tuple[Asset, pygame.Rect, pygame.Rect]]:
    """Each of `here` ((ID, art), in order) standing on a shelf `span` (left x, right x, base
    y) at `scale`: art, where it is drawn, where it is pressed. Packed with even gaps between
    them (T017B round 4: wide and narrow ones share a shelf), or the first and last at the
    shelf's `ends` (round 5), or one to each of `bins`."""
    (left, right, base), spots = span, {}
    widths = [round((art.hit or (0, 0, *art.display))[2] * scale) for _, art in here]
    step = (right - left) / max(len(here), 1)
    ends = ends and len(here) > 1
    gap = (right - left - sum(widths)) / (len(here) - 1 if ends else len(here) + 1)
    x = left if ends else left + gap  # the next hit's left
    for i, (item, art) in enumerate(here):
        hx, hy, hw, hh = art.hit or (0, 0, *art.display)
        if bins:
            x = left + (i + 0.5) * step - widths[i] / 2
        h = round(art.display[1] * scale)
        rect = pygame.Rect(
            round(x) - round(hx * scale),  # its hit from round(x), widths[i] wide
            round(base - art.anchor[1] * h),
            round(art.display[0] * scale),
            h,
        )
        hit = pygame.Rect(
            rect.x + round(hx * scale),
            rect.y + round(hy * scale),
            round(hw * scale),
            round(hh * scale),
        )
        spots[item] = (art, rect, hit)
        x += widths[i] + gap
    return spots


def _standing(asset: Asset, at: tuple[int, int]) -> pygame.Rect:
    """`asset`'s display rect with its anchor on scene point `at`."""
    (w, h), (ax, ay) = asset.display, asset.anchor
    return pygame.Rect(round(at[0] - ax * w), round(at[1] - ay * h), w, h)


def _turned(rect, pivot, at, degrees: float) -> pygame.Rect:
    """The box around `rect` turned `degrees` clockwise on screen about `pivot` (both in the
    same coordinates), with `pivot` moved to `at`."""
    r, pivot = pygame.Rect(rect), pygame.Vector2(pivot)
    corners = [
        (pygame.Vector2(c) - pivot).rotate(degrees) + at
        for c in (r.topleft, r.topright, r.bottomleft, r.bottomright)
    ]
    xs, ys = [c.x for c in corners], [c.y for c in corners]
    left, top = math.floor(min(xs)), math.floor(min(ys))
    return pygame.Rect(left, top, math.ceil(max(xs)) - left, math.ceil(max(ys)) - top)


def tip_motion(t: int) -> tuple[float, float, float]:
    """A tipped jigger `t` ns into its tip, each 0..1: how far it has come over (reach), how
    far it is tilted, and how much of it has poured out. One click plays it all (T014)."""
    tilted = REACH_NS + TILT_NS
    upright = tilted + TIP_HOLD_NS + TILT_NS
    reach = _part(t, 0, REACH_NS) - _part(t, upright, REACH_NS)
    tilt = _part(t, REACH_NS, TILT_NS) - _part(t, tilted + TIP_HOLD_NS, TILT_NS)
    return reach, tilt, _part(t, tilted, TIP_HOLD_NS)


class Tip(NamedTuple):
    """A jigger being tipped into `vessel`: when it started (game time), the colour of what
    it held, how much of that landed and how much overflowed, and the notice it set (shown
    once it pours). The visit records the transfer at the click; this only draws it. With
    `ice`, the scoop or tongs (`art`) tipping that ice in instead, from `hand` (T017)."""

    start_ns: int
    vessel: str
    color: tuple[int, int, int]
    landed_ul: int
    spilled_ul: int
    notice: str
    art: str = JIGGER
    ice: str | None = None
    hand: tuple[float, float] | None = None  # the tool's pivot in hand when clicked (scene)


_liquid_rows = lru_cache(maxsize=16)(liquid_rows)


def _s(ms: int) -> str:
    return f"{ms / 1000:.1f}"


def _ml(ul: int) -> str:
    return f"{ul / 1000:.1f}"


def _turns(t, rotations: float) -> str:
    """Full turns, as shown: "1 turn", "4 turns"."""
    n = int(rotations + 1e-9)
    return t("bar.turn" if n == 1 else "bar.turns", n=n)


def _pressed(app: App, buttons: ButtonList, event) -> str | None:
    """The button activated by this event, if any, with its click (T042)."""
    if action := buttons.handle(event):
        app.audio.play("button_clicks")
    return action


def _draw_frame(app: App, screen, title: str, subtitle: str = "", top: int = 90) -> None:
    """The menus' screens: the user's painting of the bar outside (D058), dimmed so the
    buttons read first, under the title."""
    app.assets.draw(screen, MENU)
    screen.fill(MENU_DIM, special_flags=pygame.BLEND_RGB_MULT)
    text = app.title_font.render(title, True, IVORY)
    screen.blit(text, text.get_rect(midtop=(CENTER_X, top)))
    if subtitle:
        text = app.font.render(subtitle, True, GOLD)
        screen.blit(text, text.get_rect(midtop=(CENTER_X, top + 70)))


TOOL_NAMES = {  # each tool a level opens, by its locale key (T032)
    "shaker": "bar.prop_shaker",
    "mixing_glass": "bar.prop_mixing_glass",
    "bar_spoon": "bar.prop_spoon",
    "crushed_ice": "bar.ice.crushed",
    "muddler": "bar.prop_muddler",
    "blender": "bar.prop_blender",
    "picks": "bar.prop_picks",
}


TOOL_AT = {  # each tool a level opens, by what is pressed and named at the bar (T032)
    "shaker": "shaker",
    "mixing_glass": "mixing_glass",
    "blender": "blender",
    "spoon": "bar_spoon",
    "muddler": "muddler",
    "ice:crushed": "crushed_ice",
    **{f"vessel:{v}": v for v in ("shaker", "mixing_glass", "blender")},
    **{f"pick:{k}": "picks" for k in PICK_ART},
}


def _locked_why(app: App, rid: str, level: int) -> str:
    """Why a recipe is locked (T032): the level that opens it and the first three things it
    still waits for (ingredients, bottles and tools), if any."""
    waiting = app.unlocks.waiting(rid, app.level)[:3]
    names = [
        app.t(TOOL_NAMES[i])
        if kind == "tool"
        else getattr(item_name(app.catalogue, i), app.session.language)
        for kind, i, _ in waiting
    ]
    if not names:
        return app.t("book.locked_level", level=level)
    return app.t("book.locked_needs", level=level, what=", ".join(names))


def _draw_notice(app: App, screen, key: str | None, y: int = 560) -> None:
    if key:
        text = app.small_font.render(app.t(key), True, IVORY)
        screen.blit(text, text.get_rect(midtop=(CENTER_X, y)))


class MainMenu:
    """Shown before any language is chosen, so labels are bilingual. With live dialogue asked
    for and no developer token, Paste code checks the playtest code on the clipboard with the
    AI service in the background (T026); once taken, it is kept on this computer (Windows
    Credential Manager) and live dialogue starts. Delete save, pressed twice, deletes the save
    Continue would load, with its guests' memories (T027)."""

    def __init__(self, app: App) -> None:
        self.app = app
        self.notice: str | None = None
        self._checked: list[tuple[str, str]] | None = None  # filled by the code check's thread
        actions = ["new_game", "continue", "delete_save", "settings", "quit"]
        if app.code_wanted:
            actions.insert(2, "playtest_code")
        self.buttons = ButtonList([(a, app.bilingual(f"menu.{a}")) for a in actions], CENTER_X, 190)

    def handle(self, event) -> None:
        action = _pressed(self.app, self.buttons, event)
        if action and action != "delete_save" and self.notice == "menu.delete_confirm":
            self.notice = None  # another choice: the deletion is not confirmed
        if action == "delete_save":
            if self.notice == "menu.delete_confirm":
                self.notice = self.app.delete_save()
            else:
                self.notice = "menu.delete_confirm" if self.app.has_save() else "menu.no_save"
        elif action == "new_game":
            self.app.go(LanguageSelect(self.app))
        elif action == "continue":
            if (notice := self.app.continue_game()) is None:  # mid-night: the bar (T033)
                self.app.go(Bar(self.app) if self.app.night_begun() else PreShift(self.app))
            self.notice = notice
        elif action == "settings":
            self.app.go(Settings(self.app, self))
        elif action == "playtest_code" and self._checked is None:
            code = (pygame.scrap.get_text() or "").strip()
            if not code or len(code) > MAX_CODE:
                self.notice = "menu.code_empty"
                return
            self.notice, self._checked, url = "menu.code_checking", [], self.app.ai_url
            found = self._checked  # ponytail: the thread appends once; update() reads it
            threading.Thread(
                target=lambda: found.append((code, check_code(url, code))), daemon=True
            ).start()
        elif action == "quit":
            self.app.running = False

    def update(self) -> None:
        if self._checked:  # the code check's answer
            (code, answer), self._checked = self._checked[0], None
            if answer == "ok" and not save_code(code):
                answer = "unsaved"
            if answer == "ok":
                self.app.connect()  # reads the saved code
            self.notice = f"menu.code_{answer}"

    def draw(self, screen) -> None:
        _draw_frame(self.app, screen, self.app.strings["en"]["app.title"])
        self.buttons.draw(screen, self.app.font)
        if self.notice:
            for i, lang in enumerate(("ko", "en")):
                text = self.app.small_font.render(self.app.strings[lang][self.notice], True, IVORY)
                screen.blit(text, text.get_rect(midtop=(CENTER_X, 600 + i * 32)))


class LanguageSelect:
    def __init__(self, app: App) -> None:
        self.app = app
        items = [("ko", app.strings["ko"]["language.ko"]), ("en", app.strings["en"]["language.en"])]
        self.buttons = ButtonList([*items, ("back", app.bilingual("common.back"))], CENTER_X, 270)

    def handle(self, event) -> None:
        action = _pressed(self.app, self.buttons, event)
        if action in ("ko", "en"):
            self.app.go(PreShift(self.app, notice=self.app.new_game(action)))
        elif action == "back":
            self.app.go(MainMenu(self.app))

    def draw(self, screen) -> None:
        s = self.app.strings
        _draw_frame(self.app, screen, s["ko"]["language.choose"], s["en"]["language.choose"])
        self.buttons.draw(screen, self.app.font)


class Settings:
    """The music, room sound and effects volumes (T042), each on its own row: click or drag
    along it, or ←/→ with it focused; heard and kept at once. Opened from the main menu or the
    bar's pause menu, which stays paused; Back or Esc returns there. Both languages, as the main
    menu's."""

    paused = True

    def __init__(self, app: App, back: MainMenu | Bar) -> None:
        self.app, self.back = app, back
        self.held: str | None = None  # the row being dragged along
        self.buttons = ButtonList([], CENTER_X, 230, height=72)
        self._label()

    def _label(self) -> None:
        app = self.app
        self.buttons.items = [
            (k, f"{app.bilingual(f'volume.{k}')}   {getattr(app.audio.volumes, k)}/{STEPS}")
            for k in KINDS
        ] + [("back", app.bilingual("common.back"))]

    def bars(self) -> dict[str, pygame.Rect]:
        """Each volume's bar, along the foot of its row."""
        return {
            k: pygame.Rect(r.x + 24, r.bottom - 16, r.w - 48, 6)
            for k, r in zip(KINDS, self.buttons.rects())
        }

    def handle(self, event) -> None:
        action = self.buttons.handle(event)
        esc = event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE
        if action == "back" or esc:
            self.app.audio.play("button_clicks")
            self.app.go(self.back)
            return
        focus = self.buttons.focus
        if event.type == pygame.KEYDOWN and event.key in (pygame.K_LEFT, pygame.K_RIGHT):
            if focus < len(KINDS):
                kind, way = KINDS[focus], 1 if event.key == pygame.K_RIGHT else -1
                self._set(kind, getattr(self.app.audio.volumes, kind) + way)
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            rows = zip(KINDS, self.buttons.rects())
            self.held = next((k for k, r in rows if r.collidepoint(event.pos)), None)
        elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
            self.held = None
        elif event.type == pygame.MOUSEMOTION and not event.buttons[0]:
            self.held = None  # let go outside the window
        if self.held and event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEMOTION):
            bar = self.bars()[self.held]
            self._set(self.held, round((event.pos[0] - bar.x) / bar.w * STEPS))

    def _set(self, kind: str, value: int) -> None:
        self.app.audio.set_volume(kind, value)
        self._label()
        if kind == "sfx":  # the others are playing: hear this one too
            self.app.audio.play("button_clicks")

    def draw(self, screen) -> None:
        app = self.app
        _draw_frame(app, screen, app.bilingual("menu.settings"))
        self.buttons.draw(screen, app.font)
        for kind, bar in self.bars().items():
            pygame.draw.rect(screen, DARK_BRASS, bar, border_radius=3)
            full = pygame.Rect(bar.topleft, (bar.w * getattr(app.audio.volumes, kind) // STEPS, 6))
            pygame.draw.rect(screen, GOLD, full, border_radius=3)
        if not app.audio.on:
            for i, lang in enumerate(("ko", "en")):
                text = app.small_font.render(app.strings[lang]["volume.no_device"], True, IVORY)
                screen.blit(text, text.get_rect(midtop=(CENTER_X, 600 + i * 32)))


def _level_text(app: App) -> str:
    """The level, its band and the XP toward the next one (T032)."""
    p, level = app.catalogue.progression, app.level
    values = {"level": level, "band": app.t(f"band.{band(p, level)}"), "xp": f"{app.xp:,}"}
    if level == len(p.levels):
        return app.t("preshift.level_max", **values)
    return app.t("preshift.level", next=f"{p.levels[level].xp:,}", **values)


class PreShift:
    """Before opening, once the last shift is over: the level rises to the XP's (T032), and the
    cash (T031); Open the bar, the Guest journal (the recipe book over
    this screen at its Guests tab, T023, or Ctrl+J; Ctrl+F at its recipes) or Buy inventory (at
    its Stock tab, where stock is bought; T031); typing goes to the search of the recipes
    and the stock. Esc or a click outside it closes it; nothing can be pinned until the bar
    is open."""

    def __init__(self, app: App, notice: str | None = None) -> None:
        self.app, self.notice = app, notice
        self.level_up = None  # what the levels reached since the last shift opened (T032)
        app.rise()  # between shifts: the level the XP has reached
        if app.level > app.seen_level:
            self.level_up = app.unlocks.opened(app.seen_level, app.level)
        app.seen_level = app.level
        items = [
            ("open", app.t("preshift.open")),
            ("journal", app.t("preshift.journal")),
            ("stock", app.t("preshift.stock")),
        ]
        self.buttons = ButtonList(items, CENTER_X, 330)
        stock = lambda iid: app.stock.get(iid, 0)  # noqa: E731
        book = RecipeBook(app.catalogue, app.session.language, app.progress, stock)
        self.book = BookView(app, book, shop=True)
        self.book_open = self.searching = False
        self.pointer = (0, 0)
        self._ime_rect: pygame.Rect | None = None

    def open_book(self, tab: str) -> None:
        self.book_open, self.book.tab = True, tab
        self._search(tab != "guests")

    def close_book(self) -> None:
        self.book_open, self.book.menu = False, None
        self._search(False)

    def _search(self, on: bool) -> None:
        """Typing goes to the book's search, or nowhere; a composition stays as typed."""
        field = self.book.field
        if not on and field.composition:
            field.insert(field.composition)
            field.composition = ""
        self.searching, self._ime_rect = on, None
        (pygame.key.start_text_input if on else pygame.key.stop_text_input)()

    def level_text(self) -> str:
        return _level_text(self.app)

    def level_up_text(self) -> str:
        """What the levels reached since the last shift opened: how many bottles and
        ingredients and recipes, and the tools by name."""
        app, opened = self.app, self.level_up
        tools = "".join(f", {app.t(TOOL_NAMES[t])}" for t in opened["tools"])
        return app.t(
            "preshift.level_up",
            level=app.level,
            items=len(opened["items"]),
            recipes=len(opened["recipes"]),
            tools=tools,
        )

    def why_not(self, rid: str) -> str:
        level = self.book.book.locked(rid)
        return _locked_why(self.app, rid, level) if level else self.app.t("book.no_shift")

    def handle(self, event) -> None:
        if event.type == pygame.MOUSEMOTION or (
            event.type == pygame.MOUSEBUTTONDOWN and event.button <= 3
        ):
            self.pointer = event.pos
        key = event.key if event.type == pygame.KEYDOWN else None
        book = self.book
        if key in (pygame.K_f, pygame.K_j) and event.mod & pygame.KMOD_CTRL:
            self.open_book("recipes" if key == pygame.K_f else "guests")
        elif not self.book_open:
            action = _pressed(self.app, self.buttons, event)
            if action == "open":
                self.app.go(Bar(self.app))
            elif action in ("journal", "stock"):
                self.open_book("guests" if action == "journal" else "stock")
        elif key == pygame.K_ESCAPE and book.menu:
            book.menu = None
        elif key == pygame.K_ESCAPE:
            self.close_book()
        elif key in (pygame.K_PAGEUP, pygame.K_PAGEDOWN):
            book.page(1 if key == pygame.K_PAGEDOWN else -1)
        elif key in (pygame.K_UP, pygame.K_DOWN) and not book.field.composition:
            book.move(1 if key == pygame.K_DOWN else -1)
        elif event.type == pygame.MOUSEWHEEL and BOOK.collidepoint(self.pointer):
            book.scroll(self.pointer, event.y)
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            self._click(event.pos)
        elif self.searching and event.type in (
            pygame.KEYDOWN,
            pygame.TEXTINPUT,
            pygame.TEXTEDITING,
        ):
            book.field.handle(event)  # Enter keeps the search: nothing to pin to yet

    def _click(self, pos) -> None:
        """The book's first control under the pointer (an open menu's before the rest); on
        nothing, a menu closes, and outside the book the book."""
        hit = next((k for k, rect in self.book.holds().items() if rect.collidepoint(pos)), None)
        if hit is None:
            self.book.menu = None
            if not BOOK.collidepoint(pos):
                self.close_book()
            return
        what = hit.removeprefix("book:")
        self.app.audio.play("button_clicks")
        self.book.press(what)
        if what == "close":
            self.close_book()
        elif what in ("search", "tab:recipes", "tab:guests", "tab:stock"):
            self._search(what != "tab:guests")

    def update(self) -> None:
        self.book.field.end_frame()

    def draw(self, screen) -> None:
        app = self.app
        subtitle = app.t("shift.number", n=app.session.shift)
        _draw_frame(app, screen, app.t("preshift.title"), subtitle)
        cash = app.small_font.render(app.t("preshift.cash", cash=dollars(app.cash)), True, IVORY)
        screen.blit(cash, cash.get_rect(midtop=(CENTER_X, 236)))
        level = app.small_font.render(self.level_text(), True, GOLD)
        screen.blit(level, level.get_rect(midtop=(CENTER_X, 272)))
        self.buttons.draw(screen, app.font)
        _draw_notice(app, screen, self.notice)
        if self.level_up:
            rows = _wrapped(app.small_font, self.level_up_text(), 900)
            y = 600 - len(rows) * app.small_font.get_linesize()
            for row in rows:
                text = app.small_font.render(row, True, GOLD)
                screen.blit(text, text.get_rect(midtop=(CENTER_X, y)))
                y += app.small_font.get_linesize()
        if self.book_open:
            caret = self.book.draw(screen, self.searching, self.why_not, None)
            if self.searching and caret != self._ime_rect:  # the IME's window at the caret
                pygame.key.set_text_input_rect(caret)
                self._ime_rect = caret


class Bar:
    """The bar, composed from the manifest's "bar" scene (T009). One offline visit plays here
    (T013, systems/visit.py): the guest talks while the player makes the drink and serves;
    talking, mixing and serving stay independent. Plus the D022 pause menu; F3 shows the
    state readout.

    A night (T033, D053): the night's guests come one after another (systems/visit.py
    `guests_for_shift`); once one has gone and been saved, the next comes in `next_guest_ms`
    later, to a fresh bar whose clock goes on. After the last, or at any time, Close the bar
    ends the night (a guest still there leaves; those yet to come do not come tonight).

    Pouring (T014, B015): pick a bottle (a recipe card row or a bottle on the counter), then
    any vessel (jigger, shaker or glass). The view zooms in on that vessel and the bottle comes
    over; holding the vessel tilts the bottle and pours, releasing sets it upright, and Finish
    pour zooms out and puts the bottle back. A full jigger is picked up and clicked onto a
    vessel to tip it in.

    Shaking (T015, B016): the shaker stands open on the counter (the tin, its strainer and
    cap beside it), so pours go into the tin; Close shaker puts the strainer on, then the cap
    (D029). With nothing picked, hold the closed shaker and move the pointer: the point it was
    grabbed by stays under the pointer and it hangs from there as on a free hinge
    (ui/shaker_swing.py, visual only), a meter beside it shows how hard, and every pointer
    position is measured (systems/shaking.py).

    Stirring (T016, B017): click the bar spoon in its holder, then hold the mixing glass or
    the glass: the view zooms in, the spoon comes over and its bowl goes round inside with the
    pointer circled around the vessel (systems/stirring.py); a guide ring shows the turn
    going on and a meter how fast. Let go, the spoon goes back and the view zooms out.

    Views (T017, D030): the ↓ key or the arrow under the counter tilts the view down to the
    work station under the bar top (its art is the user's), ↑ or its arrow back up; not in
    the middle of a pour, shake or stir, and whatever is picked comes along. The
    conversation, recipe card and typing field each shrink to a strip with their arrow.

    Ice and straining (T017, D031): at the work station, click the ice well's big cubes (the
    tongs) or small cubes or crushed ice (the scoop); the view comes back up with it in hand,
    and each click on the shaker (open), mixing glass or glass tips one more in. Click the
    closed shaker (its cap comes off) or the mixing glass, then the glass, and hold to strain
    it in, its ice left behind; Finish pour puts it back. Serve hands over the glass.

    The recipe book (T018, ui/recipe_book.py): the Recipe book button or Ctrl+F opens it over
    the stage, typing in its search; the guest talks on and time goes on. A click on the chat
    field types there again, on the search back there, each keeping its draft. Pin to card
    (or Enter in the search) puts an unlocked recipe on the card, or changes it, at any time
    before the drink is served, and closes it; so do the button again, Esc and a click outside
    it. The card starts empty and nothing else pins (D057); Serve needs a pin.

    The guest journal (T023, ui/journal.py) is the book's Guests tab, or Ctrl+J: typing stays
    in the chat field, and the facts the guest at the bar reveals show as they are said."""

    def __init__(
        self,
        app: App,
        opened_ns: int | None = None,
        tab: str | None = None,
        not_before: int | None = None,
    ) -> None:
        """The night's next guest comes in (T033): the bar opened at `opened_ns` (its clock
        goes on), the recipe book still open at its `tab`; not before `not_before` (game time).
        With live or mock dialogue a returning guest's greeting is asked of the AI at once and
        they come in once it is here, or with the written one after GREETING_WAIT_NS (T033C)."""
        self.app = app
        t, session = app.t, app.session
        self._last_ns = app.sim.sim_ns
        self.opened_ns = app.sim.sim_ns if opened_ns is None else opened_ns
        self.next_ns: int | None = None  # when the night's next guest comes in (T033)
        self.coming = False  # a guest has gone and another comes tonight, once the bar is clear
        cid = next_guest(app.catalogue, session.shift, session.visited)  # None: all have been
        # returns (T028), by the guest's relationship stage (T032)
        script = cid and script_for(app.catalogue, cid, session.shift, app.visits, app.bands())
        earlier = [v for v in app.visits if v.character_id == cid and v.shift < session.shift]
        self.visit = (
            None
            if cid is None
            else Visit(
                app.catalogue,
                script,
                session.shift,
                session.language,
                app.sim.sim_ns,
                earlier,
                app.stock,  # what the visit uses is taken off once it is saved (T031)
                app.progress,  # what the level has opened (T032)
                app.stage(cid)[0].stage_id,  # how well the guest knows the bartender (T032)
                arriving=True,  # they come in below, or once their greeting is here (T033C)
            )
        )
        live = app.runner and self.visit
        if self.visit:  # the AI writes their lines nobody asked for (T033C)
            self.visit.ai_lines = app.runner is not None
        self.save_id = app.save_id() if live else None  # for AI requests
        self.memory = app.memory_of(cid) if live else ("", ())  # the guest's, for AI requests
        self.failed: tuple[DialogueRequest, int, str] | None = None  # a reply that failed (T026)
        self._cue_job: tuple[object, JobRequest] | None = None  # the AI asked for a cue (T033C)
        if app.runner and self.visit:  # a reply to an earlier, abandoned visit never lands here
            app.runner.cancel_encounter(self.visit.encounter.encounter_id)
        now = app.sim.sim_ns
        self.arrive_ns = now if not_before is None else not_before  # the guest, at the earliest
        self.greeted_by = now + GREETING_WAIT_NS  # or with the written greeting (T033C)
        self._greeting_job: JobRequest | None = None
        self._greeting: DialogueReply | None = None  # the AI's, once checked
        if live and script.greeting:  # a return: the greeting chooses their order (T033C)
            request = build_request(
                self.visit, now, self.save_id, memory=self.memory, cue="greeting"
            )
            eid = self.visit.encounter.encounter_id
            self._greeting_job = app.runner.submit(eid, 0, "greeting", request)
        if self.visit and self._greeting_job is None and self.arrive_ns <= now:
            self.visit.arrive(None, now)
        self.field = TextField()
        placed = app.assets.placed(SCENE)
        self.homes = {a.asset_id: r for a, r in placed}
        self._well_ice: tuple[pygame.Surface, pygame.Rect, bool] | None = None  # laid out once
        hits = {a.asset_id: pygame.Rect(a.hit).move(r.topleft) for a, r in placed if a.hit}
        self.mix_rect, self.jigger_rect = hits[TIN], hits[JIGGER]
        self.mixing_glass_rect = hits[MIXING_GLASS]
        holder, spoon = app.assets.manifest.by_id[HOLDER], app.assets.manifest.by_id[SPOON]
        place = self.homes[HOLDER]  # the spoon's bowl rests at the holder's pivot
        self.spoon_home = (place.x + holder.pivot[0], place.y + holder.pivot[1])
        leaning = _turned(spoon.hit, spoon.pivot, self.spoon_home, -90 - SPOON_LEAN)
        self.spoon_rect = hits[HOLDER].union(leaning)  # click the spoon or its holder
        upright = pygame.Rect(-MUDDLER_W // 2, -MUDDLER_LEN, MUDDLER_W, MUDDLER_LEN)
        box = _turned(upright, (0, 0), self.spoon_home, MUDDLER_LEAN)
        # Leaning out of the spoon's holder: its head, right of the spoon and above the holder
        # (the spoon's), pressed before the spoon.
        self.muddler_rect = pygame.Rect(
            leaning.right, box.top, box.right - leaning.right, hits[HOLDER].top - box.top
        )
        blender = app.assets.manifest.by_id[BLENDER]
        self.homes[BLENDER] = _standing(blender, BLENDER_AT)
        self.blender_rect = _hit(blender, self.homes[BLENDER])
        self._blend_press: int | None = None  # pressed with nothing in hand: blend, or a click
        shaker = app.assets.manifest.by_id[SHAKER]  # in hand, it stands where the tin does
        tin_at = next(p.at for p in app.assets.manifest.scenes[SCENE] if p.asset == TIN)
        self.shaker_home = _standing(shaker, tin_at)
        self.shaker_rect = pygame.Rect(shaker.hit).move(self.shaker_home.topleft)
        seat = (tin_at[0], self.homes[TIN].y + STRAINER_SEAT)
        by_id = app.assets.manifest.by_id
        self._on_shaker = {  # where the strainer and cap sit when it is closed
            STRAINER: _standing(by_id[STRAINER], seat),
            CAP: _standing(by_id[CAP], (seat[0], seat[1] - CAP_SEAT)),
        }
        items = [
            ("recipe", t("bar.recipe_book")),
            ("shaker", t("bar.close_shaker")),  # or "Open shaker" once closed (D029)
            ("serve", t("bar.serve")),
            ("close", t("bar.close")),
        ]
        top = RECIPE_RECT.bottom + 16
        self.buttons = ButtonList(items, RECIPE_RECT.centerx, top, RECIPE_RECT.width, 36, 6)
        pause_items = [
            ("resume", t("bar.resume")),
            ("settings", t("menu.settings")),
            ("menu", t("results.main_menu")),
        ]
        self.pause_buttons = ButtonList(pause_items, CENTER_X, 300)
        self.router = InputRouter(self.field, FIELD_RECT, self.buttons, {})
        book = RecipeBook(app.catalogue, session.language, app.progress, self._left)
        self.book = BookView(app, book, self._live)
        self.book_open = False
        self.notice: str | None = app.ai_notice if self.visit else "bar.no_guest"
        if self.visit and not self.visit.arrived:
            self.notice = "bar.arriving"
        self.save_notice: str | None = None
        self.spilled_ul = 0  # the last pour's overflow, for its notice
        self.out_of: str | None = None  # the last item found out of stock (T031, D048)
        self.locked: tuple[str, int] | None = None  # the last thing not open: name, level (T032)
        self.shaken = ("", "")  # the last shake's seconds and style, for its notice
        self.stirred = ("", "")  # all the stirring's seconds and turns, for its notice
        self.blended = ""  # all the blending's seconds, for its notice (T017C)
        self.pressed = 0  # all the muddling's presses, for its notice
        self.pointer: tuple[int, int] = (0, 0)  # the last pointer point (logical)
        self.grip = pygame.Rect(shaker.hit).center  # where the shaker in hand is held (image)
        self._shaker_back: tuple[int, tuple[int, int]] | None = None  # set down: when, from
        self.swing: Swing | None = None  # the shaker in hand, swinging about its grip
        self.show_state = False
        # The pour view's motion, each 0..1 in game time: zoom, bottle brought over, tilt.
        self.zoom = self.reach = self.tilt = 0.0
        self.focus: str | None = None  # the vessel the view zooms on
        self.shown: str | None = None  # the bottle out of its place
        self.lifted: str | None = None  # the vessel out of its place, strained from (T017)
        self.ice_shown, self.ice_into = "small", "glass"  # the ice last taken, and where to
        catalogue = app.catalogue
        jarred = {b.ingredient_id for b in catalogue.bottles.values()}
        garnishes = [  # the tray's: one kept in a jar, or a coating, comes only from its jar
            i  # or shaker (T017C)
            for i, d in catalogue.ingredients.items()
            if d.category == "garnish" and i not in jarred and i not in RIMS
        ]
        self.garnish_spots = dict(zip(garnishes, GARNISH_SPOTS[:-1]))  # the picks: the last
        self.glass_spots = dict(
            zip([g for g in RACK_GLASSES if g in catalogue.glasses], GLASS_SPOTS)
        )
        by_id = app.assets.manifest.by_id
        glasses = [(g, by_id[d.asset_id]) for g, d in catalogue.glasses.items()]
        half = (len(glasses) + 1) // 2
        self.fridge_glasses = {}  # all of them, kept cold: art, where drawn, where pressed
        for span, row in zip(FRIDGE_GLASS_SHELVES, (glasses[:half], glasses[half:])):
            self.fridge_glasses |= _packed(row, span, SHELF_SCALE[RIGHT_FRIDGE])
        self.shelves = {place: self._shelved(place) for place in SHELF_SPANS}
        self.picked: str | None = None  # the bottle in hand
        self.spirit: str | None = None  # the alcohol fetched to the counter (SPIRIT_AT)
        self.others: list[str] = []  # anything else fetched to it, longest there first
        self._garnish_heaps: dict[str, pygame.Surface] = {}  # laid out once
        self.garnish_shown = next(iter(garnishes), None)  # the garnish last taken
        self.tip: Tip | None = None  # the jigger being tipped, while it is out of its place
        # The spoon's motion, each 0..1 in game time: risen out of its holder, come over to the
        # vessel it stirs (or stirred), and the angle its bowl was last seen at.
        self.spoon_up = self.spoon_reach = 0.0
        self.muddler_up = 0.0  # risen out of the holder when picked (T017C)
        self.spoon_in: str | None = None
        self.spoon_angle = 0.0
        self.ice_turn: dict[str, float] = {}  # how far each vessel's ice has gone round (rad)
        self.ice_spin = 0.0  # how fast the stirred vessel's ice goes round (rad/ns)
        self._overflow: dict[str, tuple[int, int]] = {}  # vessel: (µl spilled, when it grew)
        self._world: pygame.Surface | None = None  # the zoomed view's 2× canvas
        self._ime_rect = None
        self.view = SCENE  # or WELL, the work station, or FRIDGE, open there (D030)
        self.down = 0.0  # 0..1 in game time: how far the view has tilted down to it
        self.open = 0.0  # 0..1: how far it has moved on from there into the fridge
        self.turn = 0.0  # turned round (SLOTS): 0 the front (counter or work station), 1 and
        # 2 the back bar
        self.fridge = RIGHT_FRIDGE  # the one open, or last opened
        self.facing = 0  # where it is turning to; past either end, round again
        self.shrunk: set[str] = set()  # panels shrunk to a strip
        self.card_scroll = 0  # px the recipe card is scrolled down
        self.chat_scroll = 0  # rows the conversation is scrolled back from its newest (T021)
        self._chat_rows = 0  # its rows when last drawn, to keep the view put as lines arrive
        self.sounding: set[str] = set()  # the sounds going on (T042)
        self._moved_at, self._moved_ns = self.pointer, self._last_ns  # the pointer's last move
        self._heard = self._hearable(self._last_ns)
        self._sync_field()
        self._sync_holds()
        if tab:
            self.open_book(tab)

    @property
    def paused(self) -> bool:
        return self.router.modal is not None

    @property
    def here(self) -> bool:
        """The guest is at the bar: come in (T033C) and not gone."""
        return self.visit is not None and self.visit.arrived and not self.visit.gone

    @property
    def encounter(self) -> Encounter | None:
        return self.visit.encounter if self.visit else None

    def guest_name(self) -> str:
        return getattr(self.visit.guest.name, self.app.session.language) if self.visit else ""

    def handle(self, event) -> None:
        # Not the wheel's legacy buttons 4/5: their pos is in window pixels, not logical.
        if event.type == pygame.MOUSEMOTION or (
            event.type == pygame.MOUSEBUTTONDOWN and event.button <= 3
        ):
            self.pointer = event.pos
            if event.type == pygame.MOUSEMOTION and self.visit:  # every position counts
                self.visit.shake_move(event.pos, self.app.sim.sim_ns)
                self.visit.stir_move(event.pos, self.app.sim.sim_ns)
                self.visit.muddle_move(event.pos)
        if event.type == pygame.KEYDOWN and event.key == pygame.K_F3:
            self.show_state = not self.show_state
            return
        if not self.paused and self._book_key(event):
            return
        # ↓/↑ look down or up while typing (the field has no use for them); with the buttons
        # focused they move between the buttons, and an IME composition keeps them.
        arrow = event.type == pygame.KEYDOWN and event.key in (pygame.K_DOWN, pygame.K_UP)
        if arrow and self.router.text_focus and not (self.paused or self.field.composition):
            self.look(event.key == pygame.K_DOWN)
            return
        # Ctrl+←/→ turn round (or into the fridge and out); plain ←/→ move the typing cursor.
        side = event.type == pygame.KEYDOWN and event.key in (pygame.K_LEFT, pygame.K_RIGHT)
        if side and event.mod & pygame.KMOD_CTRL and not (self.paused or self.field.composition):
            self.side(1 if event.key == pygame.K_RIGHT else -1)
            return
        # The wheel over the conversation scrolls it back (T021; clamped as drawn).
        chat = "transcript" not in self.shrunk and self.transcript_rect().collidepoint(self.pointer)
        if event.type == pygame.MOUSEWHEEL and chat:
            self.chat_scroll = max(0, self.chat_scroll + event.y * CHAT_ROWS)
            return
        # The wheel over the recipe card, or Page Up/Down, scrolls it (clamped as laid out).
        if event.type == pygame.MOUSEWHEEL and self.recipe_rect().collidepoint(self.pointer):
            self.card_scroll = max(0, self.card_scroll - event.y * SCROLL)
            return
        if event.type == pygame.KEYDOWN and event.key in (pygame.K_PAGEUP, pygame.K_PAGEDOWN):
            page = CARD_VIEW.h - self.app.small_font.get_linesize()
            way = 1 if event.key == pygame.K_PAGEDOWN else -1
            self.card_scroll = max(0, self.card_scroll + way * page)
            return
        esc = event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE
        if event.type in PAUSE_EVENTS or (esc and not self.paused):
            if not self.paused:
                self._apply(self.router.open_modal(self.pause_buttons))
        elif esc:
            self.router.close_modal()
        else:
            self._apply(self.router.handle(event))

    def _book_key(self, event) -> bool:
        """Ctrl+F opens the recipe book at its search (T018), Ctrl+J at the guest journal
        (T023). While it is open, Esc closes
        a filter's menu, else the book; ↑/↓ choose a recipe while typing, Enter in its search pins that one, Page Up/Down
        and the wheel over it scroll it, and the view stays (no turning). True if used."""
        key = event.key if event.type == pygame.KEYDOWN else None
        ctrl = key is not None and event.mod & pygame.KMOD_CTRL
        if key in (pygame.K_f, pygame.K_j) and ctrl:
            self.open_book("recipes" if key == pygame.K_f else "guests")
            return True
        if not self.book_open:
            return False
        router = self.router
        typing = router.text_focus and not router.field.composition
        if key == pygame.K_ESCAPE and self.book.menu:
            self.book.menu = None
        elif key == pygame.K_ESCAPE:
            self.close_book()
        elif key in (pygame.K_UP, pygame.K_DOWN) and typing:
            self.book.move(1 if key == pygame.K_DOWN else -1)
        elif key in (pygame.K_RETURN, pygame.K_KP_ENTER) and typing and self._searching():
            self._pin(self.book.selected)
        elif key in (pygame.K_PAGEUP, pygame.K_PAGEDOWN):
            self.book.page(1 if key == pygame.K_PAGEDOWN else -1)
        elif event.type == pygame.MOUSEWHEEL and BOOK.collidepoint(self.pointer):
            self.book.scroll(self.pointer, event.y)
        elif not (key in (pygame.K_LEFT, pygame.K_RIGHT) and ctrl):  # (no turning)
            return False
        return True

    def open_book(self, tab: str = "recipes") -> None:
        """Open the recipe book at `tab`: the recipes, the card's recipe chosen if nothing is,
        or the stock, typing in its search; or the guests, typing in the chat."""
        self.book_open, self.book.tab = True, tab
        self.book.refresh()  # what is makeable with what is left now (T031)
        self.book.show(self.visit.recipe_id if self.visit else None)
        self._type_in(self.book.field if tab != "guests" else self.field)

    def _left(self, item: str) -> int:
        """What is left of an inventory item in stock: the visit's use taken off while it
        lasts (T031, D048)."""
        visit = self.visit
        if visit and not visit.gone:
            return visit.left(item)
        return self.app.stock.get(item, 0)

    def _live(self):
        """The visit under way as recorded so far, for the journal (T023)."""
        return self.visit.record if self.here else None

    def close_book(self) -> None:
        """Typing goes back to the chat field, its draft as it was."""
        self.book_open = False
        self._type_in(self.field)

    def _searching(self) -> bool:
        return self.router.field is self.book.field

    def _type_in(self, field: TextField) -> None:
        """Typing goes to `field` (the chat or the book's search); an IME composition in the
        other is committed to its draft first."""
        if self.router.field is not field:
            self.router.set_text_focus(False)
            self.router.field = field
        self.router.set_text_focus(True)

    def _book_press(self, what: str) -> None:
        self.book.press(what)  # its filters and list; any press but a menu's closes the menu
        if what == "close":
            self.close_book()
        elif what == "pin":
            self._pin(self.book.selected)
        elif what in ("search", "chat", "tab:recipes", "tab:guests", "tab:stock"):
            typed = what in ("search", "tab:recipes", "tab:stock")
            self._type_in(self.book.field if typed else self.field)

    def _pin(self, rid: str | None) -> None:
        """Pin to card: the card shows it, from the top, and the book closes."""
        if rid is None or self.why_not(rid):
            return
        self.visit.choose_recipe(rid)
        self.card_scroll = 0
        self.close_book()

    def why_not(self, rid: str) -> str | None:
        """Why a recipe can't be pinned to the card now, if it can't."""
        t, book = self.app.t, self.book.book
        if level := book.locked(rid):
            return _locked_why(self.app, rid, level)
        if missing := book.missing(rid):
            names = ", ".join(self._name(self.app.catalogue.ingredients[i]) for i in missing)
            return t("book.no_bottle", names=names)
        if blocked := self._drink_blocked():
            return t(blocked, name=self.guest_name())
        return t("book.pinned") if rid == self.visit.recipe_id else None  # any time (D057)

    def _apply(self, routed) -> None:
        if routed is None:
            return
        kind, value = routed
        visit, now = self.visit, self.app.sim.sim_ns
        plate = kind == "hold" and value.split(":")[0] in PLATES
        if kind in ("button", "modal") or plate and value not in ("book:chat", "book:search"):
            self.app.audio.play("button_clicks")
        if kind in ("hold", "miss") and not value.startswith("book:"):
            self.book.menu = None  # a click anywhere else closes a filter's menu (T018)
        if kind == "send":  # the field sends only while the guest can answer
            revision = visit.say(value, now, scripted=self.app.runner is None)
            if self.app.runner:
                self._ask(revision, now)
            self._sync_field()
        elif kind == "miss" and self.book_open:  # outside it and the panels: closes the book
            panels = (self.transcript_rect(), self.recipe_rect(), BOOK)
            if not any(p.collidepoint(self.pointer) for p in panels):
                self.close_book()
        elif kind == "miss":  # a click on nothing, not on a panel: out of the pour view
            panels = (self.transcript_rect(), self.recipe_rect())
            if (
                visit
                and visit.target
                and self.pointer
                and not any(p.collidepoint(self.pointer) for p in panels)
            ):
                visit.finish_pour(now)
        elif kind == "hold" and value.startswith("panel:"):
            self.shrunk ^= {value.removeprefix("panel:")}
        elif kind == "hold" and value == "chat:latest":  # back to the newest line (T021)
            self.chat_scroll = 0
        elif kind == "hold" and value.startswith("ai:"):  # after a failed reply (T026)
            self._choose(value.removeprefix("ai:"))
        elif kind == "hold" and value.startswith("book:"):
            self._book_press(value.removeprefix("book:"))
        elif kind == "hold" and value == "look":
            self.look(self.view == SCENE)
        elif kind == "hold" and value in ("side:left", "side:right"):
            self.side(-1 if value == "side:left" else 1)
        elif kind == "hold" and value.startswith("fridge:"):
            self.open_fridge(value.removeprefix("fridge:"))
        elif kind == "hold":
            try:
                self._hold(value, now)
            except OutOfStock as out:  # none left (T031): a garnish in hand goes back
                self.notice, self.out_of = "bar.out_of", out.item
                if visit.garnish == out.item:
                    visit.put_down()
            except Locked as locked:  # not open at the level yet (T032)
                what = locked.item
                name = self.app.t(TOOL_NAMES[what]) if what in TOOL_NAMES else self._name_of(what)
                self.notice, self.locked = "bar.locked", (name, locked.level)
        elif kind == "release" and value == "pour" and visit is not None:
            if spilled := visit.end_pour(now):
                self.notice, self.spilled_ul = "bar.spilled", spilled
        elif kind == "release" and value == "vessel:shaker" and visit and visit.shake:
            self._shaker_back = (now, self.shaker_offset(now))
            click = now - visit.shake.start_ns < CLICK_NS
            shaken = visit.end_shake(now)
            if shaken is None and click and visit.can_strain("shaker"):  # a click: to strain
                visit.pick_source("shaker", now + SHAKE_NS)  # its cap comes off once it is down
                self.notice = None
            else:
                self._set_down(shaken)
        elif kind == "release" and visit and visit.stir:  # the spoon goes back
            self._stirred(visit.end_stir(now))
        elif kind == "release" and visit and visit.muddle:  # the muddler goes back (T017C)
            muddled = visit.end_muddle(now)
            self.notice, self.pressed = (
                ("bar.muddled", self._presses())
                if muddled
                else (
                    "bar.not_muddled",
                    0,
                )
            )
        elif kind == "release" and value == "vessel:blender" and visit:
            self._release_blender(now)
        elif kind == "button":
            self._button(value)
        elif kind == "modal" and value == "resume":
            self.router.close_modal()
        elif kind == "modal" and value == "settings":  # and back here, still paused
            self.app.go(Settings(self.app, self))
        elif kind == "modal":  # leaving mid-visit saves nothing; the visit starts over
            self.app.session = None
            self.app.go(MainMenu(self.app))

    def look(self, down: bool) -> None:
        """Tilt down to the work station, or back up to the guest (D030), from the fridge too.
        Not in the middle of a pour, shake or stir, nor turned round to the back bar; whatever
        is picked comes along."""
        if down == (self.view != SCENE) or self.turn or self.facing or self._busy():
            return
        self.view = WELL if down else SCENE

    def side(self, way: int) -> None:
        """Ctrl+← (-1) or Ctrl+→ (1), or the arrows beside ↓ (T017B, D030): turn round a
        screen's width that way, from the counter or the work station (the front) to the back
        bar's left half, its right half and the front again, tilting back down to the work
        station if it was there. In a fridge, the way back to the work station closes it. Not
        in the middle of a pour, shake, stir or a move."""
        if self.view == FRIDGE:
            if way == -FRIDGE_SIDE[self.fridge]:
                self.view = WELL
        elif self._settled() and not self._busy():
            self.facing += way

    def open_fridge(self, fridge: str) -> None:
        """A click on a fridge's door at the work station opens it (T017B)."""
        if self.view == WELL and self._settled() and not self._busy():
            self.fridge, self.view = fridge, FRIDGE

    def _settled(self) -> bool:
        """The view is at rest: not turning, tilting, or opening or closing a fridge."""
        down = self.view != SCENE and self.facing % SLOTS == 0
        at = (float(self.facing), float(down), float(self.view == FRIDGE))
        return (self.turn, self.down, self.open) == at

    def _busy(self) -> bool:
        """Hands busy with a pour, shake, stir or the jigger's tip: the view stays (said)."""
        visit = self.visit if self.here else None
        if self.zoom or self.tip or (visit and (visit.target or visit.mixing)):
            self.notice = "bar.hands_busy"
            return True
        return False

    def _hold(self, name: str, now: int) -> None:
        """A press: pour (held), a vessel, the spoon or a bottle (a click picks them)."""
        visit, self.notice = self.visit, self._drink_blocked()
        if self.notice:
            return
        kind, _, what = name.partition(":")
        if kind == "pour":
            visit.start_pour(now)
        elif kind == "ice":  # from the ice well; back up with it in hand
            visit.pick_ice(what)
            self.ice_shown = what
            self.look(False)
        elif kind == "garnish" and visit.pick:  # skewered on the pick in hand (T017C)
            self.garnish_shown = what
            if what in RIMS:
                self.notice = "bar.rim_only"
            else:
                self.notice = "bar.skewered" if visit.skewer(what) else "bar.pick_full"
        elif kind == "garnish":  # from its container; back up with it in hand
            visit.pick_garnish(what)
            self.garnish_shown = what
            if visit.garnish:  # (the same again puts it back)
                self.look(False)
        elif kind == "pick":  # a cocktail pick: garnishes are skewered on it here (T017C)
            visit.pick_pick(what)
        elif kind == "glass":  # from the rack onto the counter, then back up
            try:
                visit.choose_glass(what)
            except InvalidTransition:
                self.notice = "bar.glass_in_use"
            else:
                self.notice = "bar.glass_chosen"
                self.look(False)
        elif kind == "vessel":
            self._press_vessel(what, now)
        elif kind == "spoon":
            visit.pick_spoon()
            self.notice = "bar.spoon_picked" if visit.spoon else None
        elif kind == "muddler":  # T017C
            visit.pick_muddler()
            self.notice = "bar.muddler_picked" if visit.muddler else None
        elif kind == "shelf":  # from the back bar, speed rack, a fridge or the counter
            self._take(what)
            if visit.bottle or visit.garnish:  # back to the counter, facing it
                self.view = SCENE
                self.facing = SLOTS if self.facing == 2 else 0  # the nearer way round
        elif bottle := self._bottle_for(what):  # "row" on the recipe card: its bottle,
            self._take(bottle)  # fetched to the counter wherever the view is
        else:  # an ingredient no bottle holds: in hand all the same
            visit.pick_bottle(what)
            self.picked = None

    def _take(self, bottle_id: str) -> None:
        """Pick a bottle: in hand and stood on the counter (T017B), or a jar's garnish in
        hand (the jar stays where it is)."""
        visit, iid = self.visit, self.app.catalogue.bottles[bottle_id].ingredient_id
        if self.app.catalogue.ingredients[iid].category == "garnish":
            self.garnish_shown = iid
            if visit.pick:  # skewered from the jar (T017C)
                self.notice = "bar.skewered" if visit.skewer(iid) else "bar.pick_full"
                if iid in RIMS:
                    self.notice = "bar.rim_only"
            else:
                visit.pick_garnish(iid)
            return
        if visit.bottle == iid and self.picked != bottle_id:
            visit.put_down()  # another bottle of the same: this one instead
        visit.pick_bottle(iid, bottle_id)
        self.picked = bottle_id
        if visit.bottle:
            self._bring(bottle_id)

    def _bring(self, bottle_id: str) -> None:
        """Stand `bottle_id` on the counter if it is not there: an alcohol at SPIRIT_AT (the
        one there goes back to its place), anything else after the others, the longest
        there going back until it fits."""
        if bottle_id == self.spirit or bottle_id in self.others:
            return
        bottle = self.app.catalogue.bottles[bottle_id]
        if self.app.catalogue.ingredients[bottle.ingredient_id].category in ALCOHOL:
            self.spirit = bottle_id
            return
        self.others.append(bottle_id)
        while (
            len(self.others) > 1
            and max(hit.right for _, _, hit in self.counter_bottles().values()) > OTHERS_SPAN[1]
        ):
            self.others.pop(0)

    def _bottle_for(self, ingredient_id: str) -> str | None:
        """The bottle of `ingredient_id` a recipe card row takes: one on the counter with
        some left, else the cheapest with some left (the house pour, D048), else the
        cheapest; a garnish's jar. None if no bottle holds it."""
        catalogue = self.app.catalogue
        recipe = self.visit.recipe if self.visit else None
        if recipe and (named := recipe.brands().get(ingredient_id)):
            return named  # the bottle the recipe's line names (D052)
        mine = [b for b, d in catalogue.bottles.items() if d.ingredient_id == ingredient_id]
        if not mine or catalogue.items_of[ingredient_id] == [ingredient_id]:
            return mine[0] if mine else None
        return pour_from(catalogue, ingredient_id, self._left, self.counter_bottles())

    def _press_vessel(self, vessel: str, now: int) -> None:
        """A picked bottle is poured into any vessel; a picked-up jigger is tipped into one; the
        picked spoon stirs the mixing glass or the glass. With nothing picked, the jigger is
        picked up when full and the shaker is picked up to shake. The shaker is poured into
        while open and shaken while closed (D029); while its parts move, a press on it does
        nothing."""
        visit, moving = self.visit, self.visit.shaker_top.moving(now)
        if visit.ice or visit.source or visit.garnish or visit.pick:
            self._press_finishing(vessel, now)
        elif (visit.bottle or visit.tipping) and not visit.can_pour_into(vessel, now):
            self.notice = self._shut(vessel, moving)
        elif visit.bottle:
            visit.aim(vessel, now)
        elif visit.tipping and vessel == "jigger":
            visit.put_down()
        elif visit.tipping:  # recorded now; the jigger comes over and tips on screen
            held = visit.vessels["jigger"].contents
            total, color = sum(held.values()), mixed_color(held, self._colors())
            landed = visit.tip(vessel, now)
            self.notice = "bar.spilled" if total > landed else "bar.transferred"
            self.tip = Tip(now, vessel, color, landed, total - landed, self.notice)
            if total > landed:
                self.spilled_ul = total - landed
        elif visit.spoon:
            if visit.start_stir(vessel, now, self.stir_centre(vessel), self.pointer):
                self.spoon_in = vessel
            else:
                where = vessel in STIRRED_IN
                self.notice = "bar.nothing_to_stir" if where else "bar.stir_where"
        elif visit.muddler:  # T017C
            if vessel not in MUDDLED_IN:
                self.notice = "bar.muddle_where"
            elif not visit.can_pour_into(vessel, now):
                self.notice = self._shut(vessel, moving)
            elif not visit.start_muddle(vessel, now, self.pointer):
                self.notice = "bar.nothing_to_muddle"
        elif vessel == "blender":  # held: it blends; a click picks it to pour (T017C)
            jar = visit.vessels["blender"]
            if jar.total_ul or jar.ice_ul or jar.pieces:
                self._blend_press = now
            else:
                self.notice = "bar.blender_empty"
        elif vessel == "jigger":
            self.notice = "bar.jigger_picked" if visit.pick_jigger() else "bar.pick_bottle"
        elif vessel == "shaker":
            if visit.start_shake(now, self.pointer):  # held by the point pressed on it
                body, home, (x, y) = self.shaker_rect, self.shaker_home, self.pointer
                x, y = min(max(x, body.left), body.right), min(max(y, body.top), body.bottom)
                self.grip = (x - home.x, y - home.y)
                grip = (x - body.centerx, self.grip[1])  # from its centre line
                contents_g = visit.vessels["shaker"].total_ul / 1000  # 1 g per ml
                _, top, width, length = self._body()
                self.swing = Swing(top, top + length, width, grip, contents_g)
            elif visit.shaker_top.strainer.on and visit.can_strain("shaker") and not moving:
                visit.pick_source("shaker", now)  # strained from already: its cap is off
            elif not moving:
                empty = not visit.vessels["shaker"].total_ul
                self.notice = "bar.shaker_empty" if empty else "bar.close_first"
        elif visit.can_strain(vessel):  # the mixing glass, with nothing picked
            visit.pick_source(vessel, now)
        else:  # the glass (or its empty place), or an empty mixing glass, with nothing picked
            no_glass = vessel == "glass" and visit.glass_id is None
            self.notice = "bar.no_glass" if no_glass else "bar.pick_first"

    def _shut(self, vessel: str, moving: bool) -> str | None:
        """Why `vessel` takes nothing now: no glass chosen yet, or the shaker's top is on
        (nothing said while its parts move)."""
        if vessel == "glass":
            return "bar.no_glass"
        return None if moving else "bar.shaker_closed"

    def _press_finishing(self, vessel: str, now: int) -> None:
        """With ice in hand, a click tips it into the vessel; with a garnish, puts it on the
        glass; with a vessel picked to strain, a click on the glass brings it over (on
        itself, puts it down) (T017)."""
        visit = self.visit
        if visit.source:
            if vessel == visit.source:
                visit.put_down()
            elif vessel == "glass" and visit.glass_id is None:
                self.notice = "bar.no_glass"
            elif vessel == "glass":
                visit.aim("glass", now)
            else:
                self.notice = "bar.strain_where"
        elif visit.garnish:  # on the glass's rim, or into a vessel (T017C)
            rim = visit.garnish in RIMS
            if rim and vessel != "glass":
                self.notice = "bar.rim_only"
            elif vessel not in DROPPED_IN:
                self.notice = "bar.garnish_where"
            elif vessel == "glass" and visit.glass_id is None:
                self.notice = "bar.no_glass"
            elif vessel == "glass" and (rim or self._on_rim()):
                self.notice = (
                    "bar.garnished" if visit.add_garnish(vessel, now) else "bar.garnish_on"
                )
            elif not visit.can_pour_into(vessel, now):
                self.notice = self._shut(vessel, visit.shaker_top.moving(now))
            else:
                visit.drop(vessel, now)
                self.notice, self.ice_into = "bar.dropped", vessel
        elif visit.pick:  # into the glass, with what is on it (T017C)
            if vessel != "glass":
                self.notice = "bar.pick_where"
            elif visit.glass_id is None:
                self.notice = "bar.no_glass"
            else:
                self.notice = "bar.pick_placed" if visit.add_pick(now) else "bar.pick_empty"
        elif vessel not in ICED:
            self.notice = "bar.ice_where"
        elif not visit.can_pour_into(vessel, now):
            self.notice = self._shut(vessel, visit.shaker_top.moving(now))
        elif (kind := visit.ice) and visit.add_ice(vessel, now):  # the tool tips it in, goes back
            self.notice = "bar.ice_added"
            hand = self.in_hand(kind)  # it comes over from there
            self.tip = Tip(
                now, vessel, (0, 0, 0), ICE_UL[kind], 0, self.notice, ICE_TOOL[kind], kind, hand
            )
            self.ice_into = vessel
        else:
            self.notice = "bar.ice_full"

    def _on_rim(self) -> bool:
        """The pointer is on the glass's top band (RIM_BAND of it): a garnish goes on the rim,
        lower down into the glass (T017C)."""
        glass = self.vessel_rects()["glass"]
        return self.camera().to_scene(self.pointer)[1] < glass.top + RIM_BAND * glass.h

    def _presses(self) -> int:
        """All the presses of the muddler on this drink's pieces so far."""
        events = self.visit.drink.events if self.visit.drink else []
        return sum(e.presses or 0 for e in events) + (
            self.visit.muddle.presses if self.visit.muddle else 0
        )

    def _release_blender(self, now: int) -> None:
        """Let go of the blender: the blades stop, or, a click, it is picked to pour into the
        glass (T017C)."""
        visit, press, self._blend_press = self.visit, self._blend_press, None
        if visit.blend_ns is not None:
            visit.end_blend(now)
            self.notice, self.blended = "bar.blended", _s(visit.mixed_ms(now, Technique.BLEND))
        elif press is not None and visit.can_strain("blender"):
            visit.pick_source("blender", now)
            self.notice = None
        elif press is not None:  # only ice or pieces in it
            self.notice = "bar.need_ingredient"

    def slush(self) -> int:
        """How far the blender's ice has turned to slush, % of its liquid (T017C)."""
        jar = self.visit.vessels["blender"]
        water = jar.contents.get(WATER, 0)
        return min(round(100 * water / max(jar.total_ul - water, 1)), 100)

    def _stirred(self, stirred) -> None:
        """The spoon is let go: say how long and how many turns the drink has been stirred in
        all, or how to stir if this time did not go round."""
        if stirred is None:
            self.notice = "bar.not_stirred"
            return
        self.notice, self.stirred = "bar.stirred", self.stir_amount(self.app.sim.sim_ns)

    def stir_amount(self, now: int) -> tuple[str, str]:
        """All the stirring of the drink so far, the stir going on included: its seconds and
        full turns, as shown."""
        visit = self.visit
        events = visit.drink.events if visit.drink else []
        turns = sum(e.rotations for e in events if e.stir)
        turns += visit.stir.rotations if visit.stir else 0
        return _s(visit.mixed_ms(now, Technique.STIR)), _turns(self.app.t, turns)

    def _set_down(self, shaken) -> None:
        """The shaker is set down: say how long the drink has been shaken in all and how this
        time, or that it was not."""
        if shaken is None:
            self.notice = "bar.not_shaken"
            return
        seconds = _s(self.visit.mixed_ms(self.app.sim.sim_ns, Technique.SHAKE))
        self.notice, self.shaken = (
            "bar.shaken",
            (seconds, self.style_text(shaken.shake, shaken.intensity)),
        )

    def _spent(self) -> tuple:
        """The finished visit's drink, the lines said while making it, the stock it used and
        wasted (T031), the bottles the drink served came from (D048) and what its long waits
        cost (T033C): finish_visit's arguments after the record."""
        visit = self.visit
        return (
            visit.evaluation, visit.busy_lines, visit.used, visit.wasted, visit.served_from,
            visit.silence(),
        )  # fmt: skip

    def face(self, now: int) -> str:
        """How the guest looks (Visit.face): listening while a draft is in the chat field."""
        return self.visit.face(now, bool(self.field.text or self.field.composition))

    def _drink_blocked(self) -> str | None:
        """Why the drink controls do nothing now, if they don't."""
        if self.visit is None:
            return "bar.no_guest"
        if not self.visit.arrived:
            return "bar.arriving"
        if self.visit.gone:
            return self._gone_notice()
        return "bar.already_served" if self.visit.served else None

    def _gone_notice(self) -> str:
        """Once the guest has gone: the next comes soon, or once the bar is cleared, or they
        were the night's last."""
        if not self.coming:
            return "bar.last_guest"
        return "bar.guest_left" if self.next_ns else "bar.clear_first"

    def bar_tidy(self) -> bool:
        """Nothing left out: the visit's counter clear (Visit.tidy) and no bottle fetched."""
        return (self.visit is None or self.visit.tidy) and not (self.spirit or self.others)

    def clear_bar(self) -> None:
        """Clear the bar (the user's request 2026-12-07): the visit's counter, and the bottles
        fetched to it go back to their places."""
        if self.visit is None or not self.visit.clear_bar(self.app.sim.sim_ns):
            return
        self.spirit, self.others = None, []
        self.notice = "bar.cleared"

    def _button(self, action: str) -> None:
        visit, now = self.visit, self.app.sim.sim_ns
        if action == "close":
            if self.here:
                self.app.finish_visit(visit.leave(), *self._spent())
            self.app.go(Results(self.app))
            return
        if action == "clear":  # once the drink is served
            self.clear_bar()
            return
        if action == "recipe":  # the recipe book (T018)
            if self.book_open and self.book.tab == "recipes":
                self.close_book()
            else:
                self.open_book()
            return
        self.notice = self._drink_blocked()
        if self.notice:
            return
        if action == "shaker":  # nothing while its parts move or it is in hand
            if visit.shaker_top.strainer.on:
                visit.open_shaker(now)
            else:
                visit.close_shaker(now)
        elif action == "serve":  # hands over the glass (D031)
            if visit.recipe_id is None:  # what it is to be judged as (D057)
                self.notice = "bar.pin_first"
            elif visit.glass_id is None:
                self.notice = "bar.no_glass"
            elif not visit.vessels["glass"].total_ul:
                held = any(visit.vessels[v].total_ul for v in STRAINED_FROM)
                self.notice = "bar.strain_first" if held else "bar.need_ingredient"
            else:
                visit.serve(now)
                self.notice, self.card_scroll = "bar.served", 0
        elif action == "discard" and visit.tipping:  # the jigger in hand (T020)
            visit.dump_jigger()
            self.notice = "bar.jigger_dumped"
        elif action == "discard" and visit.discard(now):
            self.notice, self.card_scroll = "bar.discarded", 0
            self.tip = self.swing = self._shaker_back = self._blend_press = None  # all still
            self._overflow.clear()

    def _ask(self, revision: int, now: int, request: DialogueRequest | None = None) -> None:
        """Send the player's message to the AI service in the background (T025); a Retry
        sends the same `request` again (T026)."""
        request = request or build_request(self.visit, now, self.save_id, memory=self.memory)
        eid = self.visit.encounter.encounter_id
        if self.app.runner.submit(eid, revision, "dialogue", request) is None:
            self._failed(request, revision, now, "busy")

    def _revision(self, encounter_id: str) -> int | None:
        """The live revision of the guest at the bar, for the runner's stale check."""
        v = self.visit  # the guest at the bar, or coming in (T033C)
        here = v is not None and not v.gone and encounter_id == v.encounter.encounter_id
        return v.encounter.revision if here else None

    def _answered(self, result: JobResult, revision: int, now: int) -> None:
        """Apply the AI's reply if it answers this message and keeps to the contract, else
        `_failed`."""
        why = result.error or ""
        if result.ok:
            try:
                reply = accept(result.value, result.request.payload, self.app.catalogue)
            except AIError as error:
                why = error.code
            else:
                self.app.ai_state = "ready"
                self.visit.mode = "live" if self.app.ai_url else "mock"  # its summary (T027)
                self.visit.answer(revision, now, reply)
                return
        self._failed(result.request.payload, revision, now, why)

    def _failed(self, request: DialogueRequest, revision: int, now: int, error: str) -> None:
        """No usable reply (T026): a lasting failure turns live dialogue off for the session
        and the script answers, as it does when the same request would fail again; otherwise
        the guest waits while the player chooses (`_choose`), time going on. Only the error's
        code or type is logged, never the conversation."""
        log.warning("no AI reply (%s)", error.split(":")[0])
        why = reason(error)
        if why in LASTING:
            self.app.go_offline(f"ai.off.{why}")
            self.notice = self.app.ai_notice
        elif why in FINAL:
            self.notice = f"bar.ai_failed.{why}"
        else:
            self.failed = (request, revision, why)
            return
        self.visit.answer(revision, now, None)

    def _call_for(self, now: int) -> None:
        """Have the AI write the line the guest is about to say (T033C: `Visit.cue`), once a
        cue, in the background; a cue said or replaced drops its job. The runner full: the
        written line."""
        cue, runner, sent = self.visit.cue, self.app.runner, self._cue_job
        if sent and sent[0] is not cue:
            if runner:
                runner.cancel(sent[1].request_id)
            self._cue_job = None
        if cue is None or self._cue_job or runner is None:
            return
        request = build_request(self.visit, now, self.save_id, memory=self.memory, cue=cue.kind)
        encounter = self.visit.encounter
        job = runner.submit(encounter.encounter_id, encounter.revision, "cue", request)
        if job is None:
            self.visit.cue_said(None, now)
        else:
            self._cue_job = (cue, job)

    def _cued(self, result: JobResult, now: int) -> None:
        """The AI's line for the cue it was asked for (T033C), if that cue still waits and the
        line keeps to the contract; else the written line. A lasting failure turns live
        dialogue off, as for a reply; only the error's code is logged."""
        sent = self._cue_job
        if sent is None or result.request.request_id != sent[1].request_id:
            return  # its cue was said or replaced
        self._cue_job = None
        self.visit.cue_said(self._line(result), now)

    def _line(self, result: JobResult) -> DialogueReply | None:
        """The AI's line in `result` if it keeps to the contract, else None (T033C). A lasting
        failure turns live dialogue off, as for a reply; only the error's code is logged."""
        why = result.error or ""
        if result.ok:
            try:
                reply = accept(result.value, result.request.payload, self.app.catalogue)
            except AIError as error:
                why = error.code
            else:
                self.app.ai_state = "ready"
                return reply
        log.warning("no AI line for the guest (%s)", why.split(":")[0])
        if (lasting := reason(why)) in LASTING:
            self.app.go_offline(f"ai.off.{lasting}")
            self.notice = self.app.ai_notice
        return None

    def _arriving(self, now: int) -> None:
        """The guest coming in (T033C): their greeting from the AI, checked; they come in once
        it is here and `arrive_ns` has come, or at `greeted_by` with the written one."""
        job = self._greeting_job
        for result in self.app.runner.poll(self._revision) if self.app.runner else ():
            if job and result.request.request_id == job.request_id:
                self._greeting, self._greeting_job = self._line(result), None
        if self._greeting_job and (self.app.runner is None or now >= self.greeted_by):
            if self.app.runner:
                self.app.runner.cancel(self._greeting_job.request_id)
            self._greeting_job = None  # too slow, or live dialogue off: the written one
        if self._greeting_job is None and now >= self.arrive_ns:
            self.visit.arrive(self._greeting, now)
            self.notice = self.app.ai_notice

    def _choose(self, action: str) -> None:
        """Retry sends the failed request again (the backend gives back a reply it already
        made); or the script answers; or play offline, for the rest of the session."""
        if self.failed is None or not self.here:
            return
        (request, revision, _), self.failed = self.failed, None
        now = self.app.sim.sim_ns
        if action == "retry" and self.app.runner:
            self._ask(revision, now, request)
            return
        if action == "offline":
            self.app.go_offline()
            self.notice = "ai.offline"
        self.visit.answer(revision, now, None)

    def update(self) -> None:
        now = self.app.sim.sim_ns
        if self.visit and not self.visit.arrived:
            self._arriving(now)
        if self.here:  # the guest's wait: a draft in the field is an answer coming (T021)
            self.visit.ai_lines = self.app.runner is not None  # their lines nobody asked for
            for result in self.app.runner.poll(self._revision) if self.app.runner else ():
                if result.request.kind == "cue":  # (T033C)
                    self._cued(result, now)
                else:
                    self._answered(result, result.request.revision, now)  # the AI's (T025)
            seeing = "transcript" not in self.shrunk and not self.chat_scroll
            self.visit.update(now, bool(self.field.text or self.field.composition), seeing)
            self._call_for(now)
        visit, app = self.visit, self.app
        if visit and visit.gone and visit.encounter.encounter_id not in app.session.visited:
            # goodbye said: the visit is a safe checkpoint, saved once
            self.save_notice = app.finish_visit(visit.record, *self._spent())
            self.coming = bool(next_guest(app.catalogue, app.session.shift, app.session.visited))
            self.notice = self._gone_notice()
        if self.coming and self.next_ns is None and self.bar_tidy():  # (T033)
            self.next_ns = now + app.catalogue.balance.next_guest_ms * NS_PER_MS
            self.notice = "bar.guest_left"  # the next guest comes in once the bar is clear
            if app.runner:  # their greeting asked for now, so it is likely here when they are
                tab = self.book.tab if self.book_open else None
                self.app.go(Bar(self.app, self.opened_ns, tab, not_before=self.next_ns))
                return
        if self.next_ns is not None and now >= self.next_ns:  # the night's next guest (T033)
            tab = self.book.tab if self.book_open else None
            self.app.go(Bar(self.app, self.opened_ns, tab))
            return
        if self.tip and now - self.tip.start_ns >= TIP_NS:
            self.tip = None  # the jigger is back in its place
        if self._blend_press is not None and self.here and self.visit.blend_ns is None:
            if self.router.captured != "vessel:blender":
                self._blend_press = None
            elif now - self._blend_press >= CLICK_NS:  # held past a click: it blends
                self.visit.start_blend(now)
        for vessel in VESSELS:  # note when each vessel last overflowed, for its running liquid
            ul = self.spilled_shown_ul(vessel, now)
            if ul > self._overflow.get(vessel, (0, 0))[0]:
                self._overflow[vessel] = (ul, now)
        self._animate(now - self._last_ns)
        if self.swing and self.here and self.visit.shake:
            self.swing.advance(self.shaker_pose(now)[0], now - self._last_ns)
        self._last_ns = now
        self._sound(now)
        self._sync_field()
        self._sync_holds()
        self._sync_buttons()
        self.field.end_frame()
        self.book.field.end_frame()

    def _animate(self, dt: int) -> None:
        """Advance the pour view's and the spoon's motion by `dt` ns of game time (frozen
        while paused). The view zooms in on the vessel poured into or stirred."""
        visit = self.visit
        stirring = visit.stirring if self.here and visit.stir else None
        muddling = visit.muddling if self.here and visit.muddle else None  # T017C
        target = (visit.target or stirring or muddling) if self.here else None
        bottle = visit.bottle if target else None
        source = visit.source if target else None  # strained from (T017)
        if target:
            self.focus = target
        if bottle and bottle != self.shown:  # a newly picked bottle comes from its place
            self.shown, self.reach = bottle, 0.0
        if source and source != self.lifted:
            self.lifted, self.reach = source, 0.0
        self.zoom = _toward(self.zoom, target is not None, dt, ZOOM_NS)
        self.reach = _toward(self.reach, (bottle or source) is not None, dt, REACH_NS)
        self.tilt = _toward(self.tilt, self.here and visit.pouring, dt, TILT_NS)
        if self.reach == 0 and bottle is None:
            self.shown = None
        if self.reach == 0 and source is None:
            self.lifted = None
        held = self.here and (visit.spoon or stirring is not None)
        self.spoon_up = _toward(self.spoon_up, held, dt, LIFT_NS)
        self.spoon_reach = _toward(self.spoon_reach, stirring is not None, dt, SPOON_NS)
        lifted = self.here and (visit.muddler or muddling is not None)
        self.muddler_up = _toward(self.muddler_up, lifted, dt, LIFT_NS)
        step = 0.0
        if stirring and visit.stir.angle is not None:
            step = math.remainder(visit.stir.angle - self.spoon_angle, math.tau)
            step = step if abs(step) < 1 else 0.0  # the stir's first angle: no jump
            self.spoon_angle = visit.stir.angle
        if dt > 0 and self.spoon_in:  # its ice follows the spoon round, and coasts to a stop
            self.ice_spin += (step / dt - self.ice_spin) * min(dt / SPIN_LAG_NS, 1.0)
            turned = self.ice_turn.get(self.spoon_in, 0.0) + self.ice_spin * ICE_DRAG * dt
            self.ice_turn[self.spoon_in] = turned
        if self.here and visit.blend_ns is not None:  # its slush whirls while it runs (T017C)
            self.ice_turn["blender"] = self.ice_turn.get("blender", 0.0) + BLEND_SPIN * dt
        front = self.facing % SLOTS == 0  # turned round, the view is level
        self.down = _toward(self.down, self.view != SCENE and front, dt, VIEW_NS)
        self.open = _toward(self.open, self.view == FRIDGE, dt, VIEW_NS)
        if self.turn != self.facing:  # a screen's width each TURN_NS, landing on the slot
            step = dt / TURN_NS
            near = min(abs(self.facing - self.turn), step)
            self.turn += near if self.facing > self.turn else -near
            if abs(self.turn - self.facing) < 1e-9:
                self.turn = self.facing = self.facing % SLOTS

    # --- what is heard (T042, B028) ---
    def _hearable(self, now: int) -> dict:
        """What the one-shot sounds follow: each plays as its part of this changes."""
        visit, falls = self.visit, self.ice_falls(now)
        kind = self.tip.ice if falls else None
        # big_ice.wav's knock comes 0.3 s in, about as long as its fall: played as it leaves.
        fallen = any(f >= (0 if kind == "big" else 1) for f in falls)
        top = visit.shaker_top if visit else None
        return {
            "fridge": self.view == FRIDGE,
            "counter": {self.spirit, *self.others} - {None},
            "poured": self.shown,
            "strained": self.lifted,
            "strainer": top is not None and top.strainer.progress(now) == 1,
            "cap": top is not None and top.cap.progress(now) == 1,
            "glass": visit.glass_id if visit else None,
            "served": visit is not None and visit.served,
            "ice": visit.ice if visit else None,
            "fallen": kind if fallen else None,
        }

    def _sound(self, now: int) -> None:
        """Play what changed since the last frame, and say what goes on (`sounding`)."""
        play, was, new = self.app.audio.play, self._heard, self._hearable(now)
        self._heard = new
        changed = {k for k in new if new[k] != was[k]}
        if "fridge" in changed:
            play("fridge_open" if new["fridge"] else "fridge_close")
        if new["counter"] - was["counter"] or "poured" in changed and was["poured"]:
            play("set_down_bottle")  # fetched to the counter, or back there after a pour
        back = "strained" in changed and was["strained"] in ("mixing_glass", "blender")
        if back or "glass" in changed and new["glass"]:
            play("set_down_glass")
        for part in ("strainer", "cap"):  # as it lands on the shaker, or comes off
            if part in changed:
                play(f"shaker_{part}")
        if "served" in changed:
            play("glass_serve")
        if "ice" in changed and new["ice"] and ICE_TOOL[new["ice"]] == SCOOP:
            play("scooping_ice")
        if "fallen" in changed and new["fallen"]:
            play(f"{new['fallen']}_ice")
        if math.dist(self.pointer, self._moved_at) >= MIN_TRAVEL:
            self._moved_at, self._moved_ns = self.pointer, now
        self.sounding = set() if self.paused or not self.here else self._going(now)

    def flowing(self) -> bool:
        """Something runs out of the tilted bottle or vessel: drawn as a stream and heard; a
        bottle that has run dry or a vessel emptied while still held shows and sounds none."""
        return self.visit.pouring and self.tilt > STREAM_FROM and not self.visit.pour.dry

    def _going(self, now: int) -> set[str]:
        """The sounds of the actions going on."""
        visit, on = self.visit, set()
        if self.flowing():
            if visit.source:
                on.add("cocktail_pour")
            else:
                jigger = visit.pour.vessel.vessel_id == "jigger"
                on.add("pour_to_jigger" if jigger else "bottle_pour")
        if self.tip and not self.tip.ice and tip_motion(now - self.tip.start_ns)[2]:
            on.add("jigger_pour")
        if any(self.overflow_running(v, now) for v in VESSELS):
            on.add("overflow")
        mixing = visit.shake or visit.stir
        if mixing and self._moved_ns > mixing.start_ns and now - self._moved_ns < MOVING_NS:
            iced = bool(visit.vessels["shaker" if visit.shake else visit.stirring].ice_ul)
            if visit.shake:
                on.add("shaker_ice" if iced else "shaker_no_ice")
            elif iced:
                on.add("ice_stir")
        return on

    def _sync_field(self) -> None:
        """Enter keeps the draft unless the guest can answer now (one turn in flight, D021)."""
        self.field.send_blocked = not (self.here and self.visit.encounter.can_send)

    def _sync_buttons(self) -> None:
        """The shaker's button opens it once its top is on (D029). The discard button, last,
        is there while a drink is started and not served: it dumps the jigger in hand, or
        throws the drink out (T020)."""
        visit, items = self.visit, self.buttons.items
        on = visit is not None and visit.shaker_top.strainer.on
        i = [action for action, _ in items].index("shaker")
        items[i] = ("shaker", self.app.t(f"bar.{'open' if on else 'close'}_shaker"))
        served = visit is not None and visit.served  # Serve becomes Clear the bar (2026-12-07)
        i = next(i for i, (action, _) in enumerate(items) if action in ("serve", "clear"))
        items[i] = (
            ("clear", self.app.t("bar.clear")) if served else ("serve", self.app.t("bar.serve"))
        )
        if items[-1][0] == "discard":
            items.pop()
        if self.here and visit.drink and not visit.served:
            items.append(
                ("discard", self.app.t(f"bar.{'dump_jigger' if visit.tipping else 'discard'}"))
            )
        self.buttons.focus %= len(items)

    def _sync_holds(self) -> None:
        """Press targets on screen: the panels' arrows; the recipe card's ingredient rows,
        which pick bottles while it is open and they are scrolled into view; the arrows to
        look down or up and to turn (or into the fridge and out), as each view has them. Then
        what is in the view once it has come to rest: at the counter, the pour view's vessel,
        or else the vessels, the spoon and the bottles fetched there; at the back
        bar, its bottles; at the work station, the ice, garnishes, rack glasses, speed rack
        bottles and the fridges' doors; in a fridge, its bottles (and the glasses). What is
        drawn over the counter comes first (the first hold under the pointer is pressed).
        With the recipe book open, only the panels' arrows, the book's and the chat field."""
        cam, vessels, (w, h) = self.camera(), self.vessel_rects(), SCREEN.size
        holds = {f"panel:{p}": self.arrow_rect(p) for p in PANELS}
        if self.chat_scroll and "transcript" not in self.shrunk:
            holds["chat:latest"] = self.latest_rect()
        if "transcript" not in self.shrunk:
            holds |= {f"ai:{a}": r for a, r in self.choice_rects().items()}
        self.router.field_rect = self.field_rect()
        if self.book_open:
            self.router.holds = holds | self.book.holds() | {"book:chat": self.field_rect()}
            return
        for font, _, _, iid, (_, y) in self._recipe_layout() if "recipe" not in self.shrunk else ():
            if iid and CARD_VIEW.top <= y and y + font.get_linesize() <= CARD_VIEW.bottom:
                row = pygame.Rect(RECIPE_RECT.x, y, RECIPE_RECT.width, font.get_linesize())
                key = f"row:{iid}"
                holds[key] = holds[key].union(row) if key in holds else row
        holds |= self._arrows()
        counter = self.counter_bottles()
        bottles = {  # on their shelves: those fetched are on the counter, those not open
            place: {b: hit for b, (_, _, hit) in s.items() if b not in counter and self.on_shelf(b)}
            for place, s in self.shelves.items()
        }  # at the level are not there (T032)
        garnishes = {g: r for g, r in self.garnish_spots.items() if self.app.progress.item(g)}
        if not self._settled():  # tilting, turning, or opening or closing a fridge
            pass
        elif self.view == FRIDGE:
            spots = {f"shelf:{k}": r for k, r in bottles[self.fridge].items()}
            if self.fridge == RIGHT_FRIDGE:
                spots |= {f"glass:{g}": hit for g, (_, _, hit) in self.fridge_glasses.items()}
            dx = FRIDGE_SIDE[self.fridge] * w
            holds |= {k: cam.rect(r.move(dx, h)) for k, r in spots.items()}
        elif self.turn:  # the back bar's half in view, where the panels leave it in sight
            back, sight = self.back_camera(), self._sight()
            on = {f"shelf:{k}": back.rect(r) for k, r in bottles[BACK].items()}
            holds |= {k: r.clip(sight) for k, r in on.items() if r.colliderect(sight)}
        elif self.view == WELL:  # the counter's out of reach
            for kind, spots in (
                ("ice", WELL_SPOTS),
                ("garnish", garnishes),
                ("pick", PICK_SPOTS),
                ("glass", self.glass_spots),
                ("shelf", bottles["speed_rack"]),
                ("fridge", self._doors()),  # where the panels leave them in sight
            ):
                holds |= {f"{kind}:{k}": cam.rect(r.move(0, h)) for k, r in spots.items()}
        elif self.visit and self.visit.target:
            holds["pour"] = cam.rect(vessels[self.visit.target])
        else:  # a vessel is picked where the aim is (ice in hand: its tool's end), first;
            # the blender last, behind the bottles fetched to the counter (T017C)
            dx, dy = self.aim()
            blender = vessels.pop("blender").move(-dx, -dy)
            holds |= {f"vessel:{v}": cam.rect(r.move(-dx, -dy)) for v, r in vessels.items()}
            holds["muddler"] = cam.rect(self.muddler_rect)
            holds["spoon"] = cam.rect(self.spoon_rect)
            holds |= {f"shelf:{b}": cam.rect(hit) for b, (_, _, hit) in counter.items()}
            holds["vessel:blender"] = cam.rect(blender)
        self.router.holds = {k: r for k, r in holds.items() if self.has_tool(k)}

    def has_tool(self, name: str) -> bool:
        """Whether what is pressed or named `name` at the bar is there: a tool the level has
        not opened is not (T032); anything else is."""
        return name not in TOOL_AT or self.app.progress.tool(TOOL_AT[name])

    def _arrows(self) -> dict[str, pygame.Rect]:
        """The view's arrows (D030): at the counter, look down and turn either way; at the
        work station, look up and turn either way; at the back bar, turn either way; in a
        fridge, look up and back out of it."""
        turns = {"side:left": TURN_LEFT, "side:right": TURN_RIGHT}
        if self.turn or self.facing:
            return turns
        if self.view == FRIDGE:  # the arrow toward the work station
            out = "side:left" if self.fridge == RIGHT_FRIDGE else "side:right"
            return {"look": LOOK_UP, out: turns[out]}
        return {"look": LOOK_DOWN if self.view == SCENE else LOOK_UP, **turns}

    # --- the panels (D030) ---
    def transcript_rect(self) -> pygame.Rect:
        if "transcript" in self.shrunk:  # a tab at the left edge
            return pygame.Rect(TRANSCRIPT_RECT.topleft, (TAB_W, TRANSCRIPT_RECT.h))
        return TRANSCRIPT_RECT

    def recipe_rect(self) -> pygame.Rect:
        if "recipe" in self.shrunk:  # a tab at the right edge
            return pygame.Rect(RECIPE_RECT.right - TAB_W, RECIPE_RECT.y, TAB_W, RECIPE_RECT.h)
        return RECIPE_RECT

    def field_rect(self) -> pygame.Rect:
        if "field" in self.shrunk:  # one line, along the bottom
            h = self.app.small_font.get_linesize() + 2 * 12  # draw_field's padding
            return pygame.Rect(FIELD_RECT.x, FIELD_RECT.bottom - h, FIELD_RECT.w, h)
        return FIELD_RECT

    def latest_rect(self) -> pygame.Rect:
        """The plate at the conversation's foot while it is scrolled back (T021), over the
        choices after a failed reply."""
        rect, h = TRANSCRIPT_RECT, self.app.small_font.get_linesize() + 8
        return pygame.Rect(rect.x + PAD, self._foot() - h, rect.w - 2 * PAD, h)

    def choice_rects(self) -> dict[str, pygame.Rect]:
        """The plates at the conversation's foot while a reply has failed (T026)."""
        if self.failed is None:
            return {}
        rect, h = TRANSCRIPT_RECT, self.app.small_font.get_linesize() + 8
        top = rect.bottom - PAD - len(AI_CHOICES) * (h + 4) + 4
        return {
            a: pygame.Rect(rect.x + PAD, top + i * (h + 4), rect.w - 2 * PAD, h)
            for i, a in enumerate(AI_CHOICES)
        }

    def _foot(self) -> int:
        """Where the conversation's lines (or the plate to the newest) end."""
        tops = [r.top - 4 for r in self.choice_rects().values()]
        return min(tops, default=TRANSCRIPT_RECT.bottom - PAD)

    def arrow_rect(self, panel: str) -> pygame.Rect:
        rect = {"transcript": self.transcript_rect, "recipe": self.recipe_rect}.get(
            panel, self.field_rect
        )()
        return pygame.Rect(rect.right - ARROW - (TAB_W - ARROW) // 2, rect.y + 8, ARROW, ARROW)

    # --- where things are, in scene coordinates ---
    def glass_place(self) -> tuple[Asset, pygame.Rect]:
        """The glass on the counter and its rect, standing at GLASS_AT; before one is
        chosen, the recipe's, for where it goes."""
        asset = self.app.assets.manifest.by_id[
            self.app.catalogue.glasses[self._glass_id()].asset_id
        ]
        return asset, _standing(asset, GLASS_AT)

    def _glass_id(self) -> str:
        if self.visit is None:
            return next(iter(self.app.catalogue.glasses))
        recipe = self.visit.recipe
        return self.visit.glass_id or (
            recipe.glass_id if recipe else next(iter(self.app.catalogue.glasses))
        )

    def vessel_rects(self) -> dict[str, pygame.Rect]:
        """Where each vessel is pressed; the shaker with its top on is the whole of it."""
        asset, rect = self.glass_place()
        glass = pygame.Rect(asset.hit).move(rect.topleft) if asset.hit else rect
        shaker = self.mix_rect
        if self.visit and self.visit.shaker_top.strainer.on:
            shaker = shaker.union(self.shaker_rect)
        return {
            "jigger": self.jigger_rect,
            "shaker": shaker,
            "mixing_glass": self.mixing_glass_rect,
            "glass": glass,
            "blender": self.blender_rect,
        }

    def tool_rects(self) -> dict[str, pygame.Rect]:
        """Everything on the counter that can be pressed, by name (a bottle fetched to it:
        its bottle ID), in the order pressed: the blender, behind the bottles, last."""
        vessels = self.vessel_rects()
        blender = vessels.pop("blender")
        rects = {
            **vessels,
            "muddler": self.muddler_rect,
            "spoon": self.spoon_rect,
            **{b: hit for b, (_, _, hit) in self.counter_bottles().items()},
            "blender": blender,
        }
        return {k: r for k, r in rects.items() if self.has_tool(k)}

    def vessel_art(self, vessel: str) -> tuple[Asset, pygame.Rect]:
        """`vessel`'s image and where it stands; the shaker's is its open tin."""
        if vessel == "glass":
            return self.glass_place()
        asset_id = VESSEL_ART[vessel]
        return self.app.assets.manifest.by_id[asset_id], self.homes[asset_id]

    def inside(self, vessel: str) -> pygame.FRect:
        """Where `vessel` holds its liquid, in scene coordinates: its `liquid` outline's box,
        else its hit region."""
        asset, rect = self.vessel_art(vessel)
        if asset.liquid:
            xs, ys = [x for x, _ in asset.liquid], [y for _, y in asset.liquid]
            box = pygame.FRect(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
        else:
            box = pygame.FRect(asset.hit or (0, 0, *asset.display))
        return box.move(rect.topleft)

    def stir_centre(self, vessel: str) -> tuple[float, float]:
        """Where to circle the pointer to stir `vessel`: the middle of its inside, on screen
        once the view has zoomed in on it."""
        rim = self.vessel_rects()[vessel]
        cam = Camera(view_rect((rim.centerx, rim.top), 1.0, POUR_ANCHOR))
        return cam.point(self.inside(vessel).center)

    def spoon_pose(self) -> tuple[tuple[float, float], float]:
        """The bar spoon's bowl tip (scene point) and its turn as drawn (degrees counter-
        clockwise from the image, which lies flat): leaning in its holder, risen when picked,
        going round in the vessel it stirs, and rising over the rims on its way between."""
        (x, y), up = self.spoon_home, ease(self.spoon_up)
        home, lean = (x, y - SPOON_LIFT * up), 90 + SPOON_LEAN
        if self.spoon_in is None or self.spoon_reach == 0:
            return home, lean
        (bx, by), angle = self._stirring_pose(self.spoon_in)
        p = ease(self.spoon_reach)
        tip = (
            home[0] + (bx - home[0]) * p,
            home[1] + (by - home[1]) * p - SPOON_ARC * math.sin(math.pi * p),
        )
        return tip, lean + (angle - lean) * p

    def _stirring_pose(self, vessel: str) -> tuple[tuple[float, float], float]:
        """The spoon in `vessel`, seen from the side: its bowl goes round inside the wall with
        the pointer's angle, so it moves left and right (a little lower in front); its top
        goes round a third as far, so it leans."""
        inside, length = self.inside(vessel), self.app.assets.manifest.by_id[SPOON].hit[2]
        a = max(inside.w / 2 - BOWL, 0.0)
        c, s = math.cos(self.spoon_angle), math.sin(self.spoon_angle)
        tip = (inside.centerx + a * c, inside.bottom - 2 + 2 * s)
        return tip, 90 + math.degrees(math.atan2(a * 2 / 3 * c, length))

    def top_rect(self, asset_id: str, now: int) -> pygame.Rect:
        """Where the strainer or cap is: beside the tin, on it, or rising over the others on
        its way between (D029)."""
        home, on = self.homes[asset_id], self._on_shaker[asset_id]
        if self.visit is None:
            return home
        top = self.visit.shaker_top
        p = ease((top.strainer if asset_id == STRAINER else top.cap).progress(now))
        lift = PART_LIFT * math.sin(math.pi * p)
        return home.move(round((on.x - home.x) * p), round((on.y - home.y) * p - lift))

    def camera(self) -> Camera:
        """The counter's view (the scene's coordinates): the work station is below it and the
        fridges either side of that (D030); turned round, the front goes off one side, or
        comes back from the other (T017B)."""
        if self.down or self.turn:
            turned, side = self.turned(), FRIDGE_SIDE[self.fridge]
            x = (turned if turned < 1.5 else turned - SLOTS) + ease(self.open) * side
            at = (x * SCREEN.w, ease(self.down) * SCREEN.h)
            return Camera(pygame.FRect(at, SCREEN.size))
        if self.focus is None or self.zoom == 0:
            return Camera(pygame.FRect(SCREEN))
        rim = self.vessel_rects()[self.focus]  # a tall one shows higher, above the field
        deep = (self.inside("blender") if self.focus == "blender" else rim).bottom - rim.top
        anchor = (POUR_ANCHOR[0], min(POUR_ANCHOR[1], FIELD_RECT.top - 8 - ZOOM * deep))
        return Camera(view_rect((rim.centerx, rim.top), self.zoom, anchor))

    def turned(self) -> float:
        """How far round the view is, 0 ≤ x < SLOTS, eased within each screen's width."""
        whole = math.floor(self.turn)
        return (whole + ease(self.turn - whole)) % SLOTS

    def back_camera(self) -> Camera:
        """The back bar's view, in its own coordinates (two screens wide): its left half at
        the first turn round, its right half at the second (T017B)."""
        return Camera(pygame.FRect((self.turned() - 1) * SCREEN.w, 0, *SCREEN.size))

    def _shelved(self, place: str) -> dict[str, tuple[Asset, pygame.Rect, pygame.Rect]]:
        """Each bottle in `place` (art, where it is drawn, where it is pressed) in that view's
        coordinates (the speed rack's in the work station's), at its scale there, standing
        on its shelf in catalogue order (T017B): the back bar's from end to end (round 5),
        the speed rack's one to a bin, the fridges' with even gaps (`_packed`)."""
        by_id, spots = self.app.assets.manifest.by_id, {}
        for shelf, span in enumerate(SHELF_SPANS[place]):
            here = [
                (b, by_id[d.asset_id])
                for b, d in self.app.catalogue.bottles.items()
                if (d.place, d.shelf) == (place, shelf)
            ]
            ends, bins = place == BACK, place == "speed_rack"
            spots |= _packed(here, span, SHELF_SCALE[place], ends, bins)
        return spots

    def counter_bottles(self) -> dict[str, tuple[Asset, pygame.Rect, pygame.Rect]]:
        """The bottles fetched to the counter (T017B), by ID: art, where each stands and
        where it is pressed; the alcohol at SPIRIT_AT, the others side by side."""
        by_id, bottles, out = self.app.assets.manifest.by_id, self.app.catalogue.bottles, {}
        if self.spirit:
            art = by_id[bottles[self.spirit].asset_id]
            rect = _standing(art, SPIRIT_AT)
            out[self.spirit] = art, rect, _hit(art, rect)
        x, _, base = OTHERS_SPAN
        for bottle_id in self.others:
            art = by_id[bottles[bottle_id].asset_id]
            hx, _, hw, _ = art.hit or (0, 0, *art.display)
            rect = _standing(art, (0, base))
            rect.x = x - hx
            out[bottle_id] = art, rect, _hit(art, rect)
            x += hw + OTHERS_GAP
        return out

    def bottle_pose(self) -> tuple[tuple[float, float], float] | None:
        """The shown bottle's mouth (scene point) and tilt angle."""
        if self.shown is None or self.focus is None:
            return None
        return self._pose(self._bottle_art(self.shown), self.focus, self.reach, self.tilt)

    def jigger_pose(self, now: int) -> tuple[tuple[float, float], float] | None:
        """The tipped jigger's rim (or the scoop's or tongs' end, tipping ice) as a scene
        point, and its tilt angle."""
        if self.tip is None:
            return None
        reach, tilt, _ = tip_motion(now - self.tip.start_ns)
        if self.tip.ice:  # the scoop or tongs, from the hand and back
            art, vessel, hand = self._tilting(self.tip.art), self.tip.vessel, self.tip.hand
            return self._pose(art, vessel, reach, tilt, -TOOL_TILT, aloft=True, home=hand)
        return self._pose(self._tilting(self.tip.art), self.tip.vessel, reach, tilt)

    def source_pose(self) -> tuple[tuple[float, float], float] | None:
        """The vessel strained from: its rim (scene point) and tilt angle (T017)."""
        if self.lifted is None or self.focus is None:
            return None
        art = self._tilting(STRAIN_ART[self.lifted])
        return self._pose(art, self.focus, self.reach, self.tilt, mouth=self._source_mouth())

    def _source_mouth(self) -> tuple[float, float]:
        """Where the vessel strained from pours, in its art's pixels: the strainer's top on
        the shaker; the mixing glass's or blender jar's spout, which leads (its art is drawn
        mirrored)."""
        by_id = self.app.assets.manifest.by_id
        if self.lifted == "shaker":
            home, on, top = self.homes[TIN], self._on_shaker[STRAINER], by_id[STRAINER].pivot
            return on.x + top[0] - home.x, on.y + top[1] - home.y
        art = by_id[STRAIN_ART[self.lifted]]
        return art.display[0] - art.pivot[0], art.pivot[1]

    def _pose(
        self,
        asset,
        vessel: str,
        reach: float,
        tilt: float,
        degrees=POUR_ANGLE,
        mouth=None,
        aloft=False,
        home=None,
    ):
        """Mouth and tilt of something poured from: from its place on the counter, beside
        `vessel` (brought over), then over its rim (tilted). Art without a pivot has no
        place, so it starts beside the vessel. `mouth` (its art's pixels) overrides the
        pivot, and `home` its place. `aloft` (the scoop or tongs): it comes over in an arc,
        above what stands on the counter, to hover over the rim, then tips."""
        rim = self.vessel_rects()[vessel]
        pivot = mouth or (asset.pivot if asset else None)
        h, ay, py = (asset.display[1], asset.anchor[1], pivot[1]) if asset else (210, 1, 37)
        near = (rim.left - 36, COUNTER_Y - ay * h + py)  # upright on the counter beside it
        pour = (rim.centerx - 4, rim.top - POUR_LIFT)
        if aloft:
            near = (pour[0], pour[1] - HOVER)
        if home is None:
            home = near
            place = self.homes.get(asset.asset_id) if asset is not None else None
            if place is None:  # a bottle on the counter: from where it stands
                stood = (r for a, r, _ in self.counter_bottles().values() if a is asset)
                place = next(stood, None)
            if place is not None:
                home = (place.x + pivot[0], place.y + pivot[1])
        r, t = ease(reach), ease(tilt)
        mouth = [home[k] + (near[k] - home[k]) * r for k in (0, 1)]
        if aloft:  # over what is on the way, no higher than it needs
            rise = min(ICE_ARC, math.dist(home, near) / 2)
            mouth[1] -= rise * math.sin(math.pi * r)
        mouth = [mouth[k] + (pour[k] - mouth[k]) * t for k in (0, 1)]
        return (mouth[0], mouth[1]), -degrees * t

    def _bottle_art(self, ingredient_id: str) -> Asset | None:
        """The bottle poured from: the one picked, else one of the ingredient on the
        counter, else its first bottle anywhere (T017B)."""
        bottles = self.app.catalogue.bottles
        bottle = self.picked if self.picked in bottles else None
        if bottle is None or bottles[bottle].ingredient_id != ingredient_id:
            bottle = self._bottle_for(ingredient_id)
        return self._tilting(bottles[bottle].asset_id if bottle else None)

    def _tilting(self, asset_id: str | None) -> Asset | None:
        """The image, if it can tilt (a pivot at its mouth or rim)."""
        asset = self.app.assets.manifest.by_id.get(asset_id) if asset_id else None
        return asset if asset is not None and asset.pivot is not None else None

    def rim(self, vessel: str) -> tuple[float, float, float, float]:
        """`vessel`'s rim (left x, right x, y), where overflow runs from, and the counter it
        stands on (y), in scene coordinates: from its manifest `surface` oval, else the top of
        its `liquid` outline, else its hit region. The shaker's is its open tin's."""
        asset, rect = self.vessel_art(vessel)
        base = rect.y + asset.anchor[1] * asset.display[1]
        if asset.surface:
            x, y, w, h = asset.surface
            return rect.x + x, rect.x + x + w, rect.y + y + h / 2, base
        if asset.liquid:
            y, left, right = _liquid_rows(asset.liquid)[0]
            return rect.x + left, rect.x + right, rect.y + y, base
        hit = pygame.Rect(asset.hit or (0, 0, *asset.display)).move(rect.topleft)
        return hit.left, hit.right, hit.top, base

    def spilled_shown_ul(self, vessel: str, now: int) -> int:
        """What has overflowed `vessel` on screen. A tipped jigger's spill shows as it pours;
        serving the drink wipes the counter."""
        if self.visit is None or self.visit.served:
            return 0
        ul = sum(self.visit.spills(vessel).values())
        if self.tip and self.tip.vessel == vessel:
            ul -= round(self.tip.spilled_ul * (1 - tip_motion(now - self.tip.start_ns)[2]))
        return ul

    def overflow_running(self, vessel: str, now: int) -> float:
        """1 while `vessel` overflows, falling to 0 over TAPER_NS once it stops."""
        if vessel not in self._overflow or not self.spilled_shown_ul(vessel, now):
            return 0.0
        return 1 - _part(now, self._overflow[vessel][1], TAPER_NS)

    def shown_ul(self, vessel: str, now: int) -> int:
        """A see-through vessel's level as drawn: what a tipped jigger is still carrying over
        is not in it yet on screen (it is in the record); the served glass goes down as the
        guest drinks it (T022)."""
        level = self.visit.vessels[vessel].total_ul
        if vessel == "glass" and self.visit.served:
            level = round(level * self.visit.drink_left(now))
        if self.tip and self.tip.vessel == vessel and not self.tip.ice:
            _, _, poured = tip_motion(now - self.tip.start_ns)
            level -= round(self.tip.landed_ul * (1 - poured))
        return level

    # --- drawing ---
    def draw(self, screen) -> None:
        app, router = self.app, self.router
        now, small = app.sim.sim_ns, app.small_font
        cam = self.camera()
        if cam.scale == 1:
            if self.down < 1 and abs(cam.view.x) < SCREEN.w:  # the counter, or some of it
                self._draw_scene(screen, cam, now)
            if self.turn:  # the back bar, or some of it
                self._draw_back_bar(screen)
            for asset, rect in app.assets.placed(WELL) if self.down else ():  # below it
                screen.blit(app.assets.image(asset.asset_id), cam.point(rect.move(0, SCREEN.h)))
            if self.down:
                self._draw_well(screen, cam)
            if self.open:  # beside the work station
                self._draw_fridge(screen, cam)
        else:  # the zoomed view: drawn from the 2× art, then fitted to the screen
            if self._world is None:
                self._world = pygame.Surface((SCREEN.w * ZOOM, SCREEN.h * ZOOM)).convert()
            size = (round(cam.view.w * ZOOM), round(cam.view.h * ZOOM))
            world = self._world.subsurface((0, 0), size)
            self._draw_scene(world, cam, now)
            if size == SCREEN.size:
                screen.blit(world, (0, 0))
            else:
                pygame.transform.smoothscale(world, SCREEN.size, screen)
        self._draw_transcript(screen)
        self._draw_recipe(screen)
        self.buttons.draw(screen, small, active=not (router.text_focus or self.paused))
        self._draw_stir_guide(screen, now)
        self._draw_tool_feedback(screen, cam, now)  # labels above the panels
        if self.book_open:  # under the status plates
            pinned = self.visit.recipe_id if self.visit else None
            searching = router.text_focus and self._searching()
            caret = self.book.draw(screen, searching, self.why_not, pinned)
        self._draw_status(screen, now)

        focused, field = router.text_focus and not self._searching(), self.field_rect()
        pygame.draw.rect(screen, WALNUT, field, border_radius=4)  # as the book's list (D058)
        lit = focused or field.collidepoint(pygame.mouse.get_pos())
        pygame.draw.rect(screen, GOLD if focused else BRASS, field, 2 if lit else 1, 4)
        typed = field.inflate(-ARROW - 12, 0).move(-(ARROW + 12) // 2, 0)  # clear of its arrow
        if not (self.field.text or self.field.composition):
            line = small.get_linesize()
            rows = _wrapped(small, app.t("bar.chat_hint"), typed.w - 24)  # draw_field's padding
            for i, row in enumerate(rows[: max(1, (field.h - 24) // line)]):
                screen.blit(
                    small.render(row, True, WARM_GREY), (field.x + 16, field.y + 12 + i * line)
                )
        typed_at = draw_field(screen, small, self.field, typed, IVORY, caret=focused)
        caret = caret if self.book_open and self._searching() else typed_at
        self._draw_arrows(screen)
        if router.text_focus and caret != self._ime_rect:  # the IME's window at the caret
            pygame.key.set_text_input_rect(caret)
            self._ime_rect = caret

        if self.paused:
            veil = pygame.Surface(screen.get_size(), pygame.SRCALPHA)
            veil.fill((*BALSAMICO, 242))
            screen.blit(veil, (0, 0))
            text = app.title_font.render(app.t("bar.paused"), True, CHAMPAGNE)
            screen.blit(text, text.get_rect(midtop=(CENTER_X, 200)))
            self.pause_buttons.draw(screen, app.font)

    def _draw_scene(self, dst, cam: Camera, now: int) -> None:
        """The room, guest, counter and props, at the camera's art scale."""
        app, visit, s = self.app, self.visit, cam.scale
        shown = self._bottle_art(self.shown) if self.shown else None
        away = shown.asset_id if shown else None  # its place on the counter is empty
        lifted = self.shaker_offset(now)
        props = False
        surfaces = {}  # each see-through vessel's liquid surface (scene y), for the streams
        spoon, muddler = self.has_tool("spoon"), self.has_tool("muddler")
        hidden = set() if self.has_tool("shaker") else set(SHAKER_PARTS)  # not open (T032)
        hidden |= set() if self.has_tool("mixing_glass") else {MIXING_GLASS}
        hidden |= set() if spoon or muddler else {HOLDER}
        for asset, rect in app.assets.placed(SCENE):
            image_id = asset.asset_id
            if asset.layer == "props" and not props:  # on the counter, under the props
                props = True
                if visit:
                    self._draw_puddles(dst, cam, now)
                if self.has_tool("blender"):  # at its back (T017C)
                    surfaces["blender"] = self._draw_blender(dst, cam, now)
                for art, stood, _ in self.counter_bottles().values():  # fetched to it
                    if art.asset_id != away:  # (unless being poured)
                        dst.blit(app.assets.image(art.asset_id, s), cam.point(stood.topleft, s))
            if asset.layer == "customer":  # the guest's own portrait, while present
                if not self.here:
                    continue
                image_id = visit.guest.expressions.get(self.face(now), visit.guest.portrait_id)
            if image_id == away or (self.tip and image_id == self.tip.art):
                continue  # drawn where it is being poured
            if image_id in hidden:
                continue
            if self.lifted and image_id in (STRAIN_ART[self.lifted], STRAINER):
                if self.lifted == "shaker" or image_id == MIXING_GLASS:
                    continue  # strained from: drawn tilted over the glass
            if lifted and image_id in SHAKER_PARTS:
                continue  # put together, in hand
            if image_id in (STRAINER, CAP):
                rect = self.top_rect(image_id, now)
            if spoon and (image_id == HOLDER and self.spoon_reach == 0 or self._spoon_in(image_id)):
                self._draw_spoon(dst, cam)  # inside: seen through the glass
            if muddler and (
                image_id == HOLDER and not self._muddling() or self._muddling(image_id)
            ):
                self._draw_muddler(dst, cam)  # in its holder, or in the vessel it presses
            dst.blit(app.assets.image(image_id, s), cam.point(rect.topleft, s))
            if asset.layer == "room":
                dst.fill(ROOM_DIM, special_flags=pygame.BLEND_RGB_MULT)
            if image_id == MIXING_GLASS and visit:
                surfaces["mixing_glass"] = self._draw_contents(dst, cam, "mixing_glass", now)
        if visit is None:
            return
        if self._spoon_in("glass"):
            self._draw_spoon(dst, cam)
        if self._muddling("glass"):
            self._draw_muddler(dst, cam)
        surfaces["glass"] = self._draw_glass(dst, cam, now)
        self._draw_gauge(dst, cam)
        if pose := self.shaker_pose(now):  # in hand, over the counter and its tools
            (gx, gy), angle = self.grip, pose[1]
            image = app.assets.image(SHAKER, s)
            blit_tilted(dst, image, (gx * s, gy * s), cam.point(pose[0], s), -math.degrees(angle))
        self._draw_shake_meter(dst, cam, now)
        if 0 < self.spoon_reach < 1:  # on its way, over everything on the counter
            self._draw_spoon(dst, cam)
        covered = lifted or visit.shaker_top.strainer.progress(now) > 0
        self._draw_brim(dst, cam, covered)
        self._draw_overflow(dst, cam, now)
        self._draw_bottle(dst, cam, surfaces)
        self._draw_source(dst, cam, surfaces, now)
        self._draw_jigger(dst, cam, surfaces, now)
        if kind := visit.ice:  # in hand, over everything: held by its handle at the pointer
            self._draw_ice_tool(dst, cam, kind, self.in_hand(kind), 0, [-1] * len(CARRIED[kind]))
        if visit.pick and self.here:  # in hand, upright under the pointer, and what is on it
            x, y = cam.to_scene(self.pointer)
            self._draw_pick(dst, cam, visit.pick, visit.skewered, (x, y + 50), 0)

    def in_hand(self, kind: str) -> tuple[float, float]:
        """The pivot (scene point) of the scoop or tongs carrying `kind` while in hand: held by
        its handle, under the pointer."""
        tool = ICE_TOOL[kind]
        art, (gx, gy) = self.app.assets.manifest.by_id[tool], TOOL_GRIP[tool]
        x, y = self.camera().to_scene(self.pointer)
        return x - gx + art.pivot[0], y - gy + art.pivot[1]

    def aim(self) -> tuple[int, int]:
        """From the pointer to what picks a vessel (scene px): with ice in hand, its scoop's or
        tongs' end that carries it; else the pointer itself, (0, 0)."""
        if not (self.visit and self.visit.ice):
            return 0, 0
        tool = ICE_TOOL[self.visit.ice]
        return TOOL_TIP[tool][0] - TOOL_GRIP[tool][0], TOOL_TIP[tool][1] - TOOL_GRIP[tool][1]

    def _muddling(self, what: str | None = None) -> bool:
        """The muddler is in a vessel pressing (`what`: that vessel, or its image)."""
        muddling = self.visit.muddling if self.here and self.visit.muddle else None
        if what is None:
            return muddling is not None
        return muddling == ({MIXING_GLASS: "mixing_glass", TIN: "shaker"}.get(what, what))

    def _draw_muddler(self, dst, cam: Camera) -> None:
        """The muddler (T017C): upright in the vessel it presses, its toothed end following the
        pointer's height down to the bottom; else leaning in the holder, risen when picked."""
        s, asset = cam.scale, self.app.assets.manifest.by_id[MUDDLER]
        upright = 90 - MUDDLER_AXIS  # degrees counter-clockwise that stand it up
        if self._muddling():
            inside = self.inside(self.visit.muddling)
            y = cam.to_scene(self.pointer)[1]
            foot, angle = (inside.centerx, min(max(y, inside.top), inside.bottom - 2)), upright
        else:
            (x, y), up = self.spoon_home, ease(self.muddler_up)
            foot, angle = (x, y - SPOON_LIFT * up), upright - MUDDLER_LEAN
        pivot = (asset.pivot[0] * s, asset.pivot[1] * s)
        blit_tilted(dst, self.app.assets.image(MUDDLER, s), pivot, cam.point(foot, s), angle)

    def _draw_blender(self, dst, cam: Camera, now: int) -> float:
        """The blender at the back of the counter (T017C), its contents seen through its jar;
        the base alone while its jar is lifted to pour. Returns its liquid's surface (scene
        y)."""
        s = cam.scale
        image = self.app.assets.image(BLENDER, s)
        x, y = cam.point(self.homes[BLENDER].topleft, s)
        if self.lifted == "blender":  # the jar is out: only the base
            jar = round(JAR_H * s)
            dst.blit(image, (x, y + jar), (0, jar, image.get_width(), image.get_height() - jar))
            return self.homes[BLENDER].bottom
        dst.blit(image, (x, y))
        if self.visit is None:
            return self.homes[BLENDER].bottom
        return self._draw_contents(dst, cam, "blender", now)

    def _draw_pick(self, dst, cam: Camera, kind: str, garnishes, tip, lean: float) -> None:
        """A cocktail pick with its tip at `tip` (scene point), leaning `lean` degrees
        clockwise, and the garnishes skewered on it, the first highest (T017C)."""
        s, assets = cam.scale, self.app.assets
        art = assets.manifest.by_id[PICK_ART[kind]]
        length = art.display[1]
        top = pygame.Vector2(0, -length).rotate(lean) + tip
        blit_tilted(
            dst, assets.image(art.asset_id, s), _scaled(art.pivot, s), cam.point(tip, s), -lean
        )
        for garnish, along in zip(garnishes, ON_PICK):
            at = top + (pygame.Vector2(tip) - top) * along
            image = self._piece(garnish, s, PIECE)
            dst.blit(image, image.get_rect(center=cam.point(at, s)))

    def _piece(self, garnish: str, s: int, k: float, squashed=False, turn=0.0) -> pygame.Surface:
        """A garnish's art at `k` × its size, flattened when muddled, turned `turn`°."""
        image = self.app.assets.image(self._art(garnish), s)
        w, h = image.get_size()
        image = pygame.transform.smoothscale(
            image, (max(1, round(w * k)), max(1, round(h * k * (0.45 if squashed else 1))))
        )
        return pygame.transform.rotate(image, turn) if turn else image

    def _draw_pieces(self, dst, cam: Camera, vessel: str) -> None:
        """The garnish pieces dropped into a see-through vessel, lying on its bottom side by
        side; pressed flat once muddled enough (T017C)."""
        held, s = self.visit.vessels[vessel], cam.scale
        pieces = [g for g in held.pieces if self._art(g)]
        if not pieces or (vessel == "blender" and self.visit.blend_ns is not None):  # whirled
            return
        box = self.inside(vessel)
        squashed = held.pressed >= self.app.catalogue.balance.min_muddle_presses
        step = box.w / (len(pieces) + 1)
        dst.set_clip(cam.rect(box, s))
        for i, garnish in enumerate(pieces):
            image = self._piece(garnish, s, PIECE, squashed, (-25, 20, -5)[i % 3])
            at = (box.x + step * (i + 1), box.bottom - image.get_height() / (2 * s))
            dst.blit(image, image.get_rect(center=cam.point(at, s)))
        dst.set_clip(None)

    def _spoon_in(self, what: str) -> bool:
        """The spoon is all the way into `what` (a vessel, or its image)."""
        vessel = "mixing_glass" if what == MIXING_GLASS else what
        return self.spoon_reach == 1 and self.spoon_in == vessel

    def _draw_spoon(self, dst, cam: Camera) -> None:
        asset, s = self.app.assets.manifest.by_id[SPOON], cam.scale
        tip, angle = self.spoon_pose()
        pivot = (asset.pivot[0] * s, asset.pivot[1] * s)
        blit_tilted(dst, self.app.assets.image(SPOON, s), pivot, cam.point(tip, s), angle)

    def _draw_puddles(self, dst, cam: Camera, now: int) -> None:
        """What overflowed each vessel, in a puddle on the counter under it (code-drawn,
        D028); it grows with the spill and stays until the drink is served."""
        s = cam.scale
        for vessel in VESSELS:
            if ul := self.spilled_shown_ul(vessel, now):
                left, right, _, base = self.rim(vessel)
                color = mixed_color(self.visit.spills(vessel), self._colors())
                center = cam.point(((left + right) / 2, base), s)
                width = self.vessel_rects()[vessel].width + puddle_width(ul)
                draw_puddle(dst, center, width * s, color, s)

    def _draw_brim(self, dst, cam: Camera, covered) -> None:
        """A nearly full jigger or open shaker tin shows its liquid at the rim: they are
        opaque, so this is how a player sees one about to overflow."""
        for vessel, away in (("jigger", self.tip), ("shaker", covered)):
            if not away:
                self._brim(dst, cam, vessel, self.visit.vessels[vessel].total_ul)

    def _brim(self, dst, cam: Camera, vessel: str, ul: int) -> None:
        """An opaque `vessel`'s liquid (`ul` of it) in its rim's oval, once nearly full."""
        s, held = cam.scale, self.visit.vessels[vessel]
        width = brim(self.wet(vessel, ul))
        asset, place = self.vessel_art(vessel)
        if not width or not asset.surface:
            return
        x, y, w, h = asset.surface
        box = pygame.Rect(0, 0, round(w * width * s), round(h * s))
        box.center = cam.point((place.x + x + w / 2, place.y + y + h / 2), s)
        color = mixed_color(held.contents, self._colors())
        pygame.draw.ellipse(dst, shade(color), box)
        pygame.draw.ellipse(dst, color, box.inflate(-2 * s, -2 * s))

    def _draw_overflow(self, dst, cam: Camera, now: int) -> None:
        """Liquid running over an overflowing vessel's rim, down both sides to the counter;
        once it stops, the last of it falls."""
        s = cam.scale
        for vessel in VESSELS:
            running = self.overflow_running(vessel, now)
            if running <= 0:
                continue
            left, right, rim, base = self.rim(vessel)
            top = rim + (base - rim) * (1 - running)
            color = mixed_color(self.visit.spills(vessel), self._colors())
            for x in (left - 2, right + 2):
                ends = cam.point((x, top), s), cam.point((x, base), s)
                pygame.draw.line(dst, shade(color), *ends, 4 * s)
                pygame.draw.line(dst, color, *ends, 2 * s)

    def _draw_glass(self, dst, cam: Camera, now: int) -> float:
        """The chosen glass, its contents and garnishes; returns the liquid's surface (scene
        y). No glass chosen: its place stays empty."""
        (asset, rect), s = self.glass_place(), cam.scale
        if self.visit.glass_id is None:
            return rect.bottom
        dst.blit(self.app.assets.image(asset.asset_id, s), cam.point(rect.topleft, s))
        surface = self._draw_contents(dst, cam, "glass", now)
        left, right, y, _ = self.rim("glass")
        by_id, drink = self.app.assets.manifest.by_id, self.visit.drink
        events = [e for e in (drink.events if drink else ()) if e.action is Technique.GARNISH]
        on = [e.ingredient_id for e in events if e.pick is None and self._art(e.ingredient_id)]
        picks: dict[int, tuple[str, list[str]]] = {}  # each pick put in, by when (T017C)
        for e in events:
            if e.pick:
                picks.setdefault(e.start_ms, (e.pick, []))[1].append(e.ingredient_id)
        half = asset.surface[3] / 2 if asset.surface else 0  # its top oval's half height
        for garnish in (g for g in on if g in RIMS):  # a coating, round the rim
            self._draw_coating(dst, cam, by_id[self._art(garnish)], (left, right, y, half))
        on_rim = [g for g in on if g not in RIMS]
        for i, garnish in enumerate(on_rim):  # on its rim, rightmost first, then leftward
            art = by_id[self._art(garnish)]  # (one without art yet is not drawn)
            at = _standing(art, (right - i * art.display[0] * 0.6, y))
            dst.blit(self.app.assets.image(art.asset_id, s), cam.point(at.topleft, s))
        for i, (kind, garnishes) in enumerate(picks.values()):  # leaning on the rim, tip in
            length = by_id[PICK_ART[kind]].display[1]
            top = (right - 4 - 10 * i, y - 22)
            tip = pygame.Vector2(0, length).rotate(PICK_LEAN) + top
            self._draw_pick(dst, cam, kind, [g for g in garnishes if self._art(g)], tip, PICK_LEAN)
        return surface

    def _draw_coating(self, dst, cam: Camera, art: Asset, rim) -> None:
        """A coating of the glass's rim (Tajín, round 6): its strip as wide as the rim and
        RIM_THICK times its own proportion thick, bent round the rim's top oval (`rim`: left
        x, right x, the oval's middle y and half height): along its back, then its front."""
        (left, right, y, half), s = rim, cam.scale
        w = max(1, round((right - left) * s))
        h = max(1, round(art.display[1] * w / art.display[0] * RIM_THICK))
        strip = pygame.transform.smoothscale(self.app.assets.image(art.asset_id, s), (w, h))
        x0, y0 = cam.point((left, y), s)
        for side in (-1, 1):
            for i in range(w):  # a column at a time, down or up to the oval's edge
                u = (i + 0.5) / w * 2 - 1
                dy = side * half * s * math.sqrt(1 - u * u)
                dst.blit(strip, (x0 + i, y0 + dy - art.anchor[1] * h), (i, 0, 1, h))

    def _art(self, ingredient: str) -> str | None:
        return self.app.catalogue.ingredients[ingredient].asset_id

    def _draw_contents(self, dst, cam: Camera, vessel: str, now: int) -> float:
        """A see-through vessel's contents drawn in code (D028), over its image: its tinted
        glass would hide liquid drawn behind it. Returns the liquid's surface y in scene
        coordinates (the bottom when empty). A glass with no `liquid` outline is an opaque
        cup: its drink shows at the rim once nearly full, and its ice not at all."""
        s, held = cam.scale, self.visit.vessels[vessel]
        asset, rect = self.vessel_art(vessel)
        shown = self.shown_ul(vessel, now)
        if not asset.liquid:
            self._brim(dst, cam, vessel, shown)
            return self.rim(vessel)[2]
        rows = _liquid_rows(asset.liquid)
        filled = filled_rows(rows, self.wet(vessel, shown))
        surface = rect.y + (filled[-1][0] if filled else rows[-1][0] + 1 if rows else rect.h)
        full = shown + held.ice_ul >= held.capacity_ul
        brimful = asset.surface if full else None  # its top oval too
        if brimful:
            surface = rect.y + brimful[1] + brimful[3] / 2
        if filled:
            color = mixed_color(held.contents, self._colors())
            draw_liquid(dst, filled, cam.point(rect.topleft, s), s, color, brimful)
        self._draw_pieces(dst, cam, vessel)
        self._draw_ice(dst, cam, vessel, now)
        return surface

    def wet(self, vessel: str, ul: int) -> float:
        """How full `vessel` looks holding `ul` of liquid (wet_fraction): the liquid fills
        its ice's gaps first, so a glass packed with ice looks full as it is about to
        overflow."""
        held = self.visit.vessels[vessel]
        if not held.ice_ul:
            return min(ul / held.capacity_ul, 1.0)
        (cubes, bands), box = self.ice_heap(vessel), self.inside(vessel)
        tops = [at[1] - ICE_CELL[kind] / 2 for kind, _, at, _ in cubes]
        top = min([*tops, *(t for t, _ in bands)], default=box.bottom)
        asset, rect = self.vessel_art(vessel)
        if asset.liquid:
            heap = share_below(_liquid_rows(asset.liquid), top - rect.y)
        else:
            heap = (box.bottom - top) / box.h if box.h else 0.0
        return wet_fraction(ul, held.ice_ul, held.capacity_ul, heap)

    def ice_heap(self, vessel: str, less: int = 0) -> tuple[list[tuple], list]:
        """The ice in a see-through vessel, heaped from its bottom in the order it went in (the
        user's art; code lays it out): each cube (kind, art, centre, in front), bottom to top,
        big ones one above another, small ones in rows; crushed ice as bands of its texture,
        (top y, height). One layer per run of the same kind; what has melted goes from the
        oldest layers first, so the newest stays whole. `less` µl are not in the top layer
        yet. Stirred, each row goes round the glass (seen from the side, every other cube at
        the back), by `ice_turn`."""
        held, box = self.visit.vessels[vessel], self.inside(vessel)
        turn = self.ice_turn.get(vessel, 0.0)
        layers: list[list] = []  # [kind, µl]
        whirled = vessel == "blender" and self.visit.blend_ns is not None  # slush (T017C)
        for kind in held.ice_order:
            ul, kind = ICE_UL[kind], "crushed" if whirled else kind
            if layers and layers[-1][0] == kind:
                layers[-1][1] += ul
            else:
                layers.append([kind, ul])
        melted = held.melted_ul
        for layer in layers:
            gone = min(melted, layer[1])
            layer[1], melted = layer[1] - gone, melted - gone
        if layers:
            layers[-1][1] -= less
        y, n, cubes, bands = box.bottom, 0, [], []
        for kind, ul in layers:
            if ul <= 0:
                continue
            if kind == "crushed":
                h = box.h * min(ul / held.capacity_ul * 2, 1)
                bands.append((y - h, h))
                y -= h
                continue
            count = round(ul * CUBES[kind] / ICE_UL[kind])
            w = h = ICE_CELL[kind]
            per_row = max(int(box.w // w), 1)
            ring = box.w / 2 - w / 2  # how far from the middle a cube goes round
            for i in range(count):
                row, col = divmod(i, per_row)
                x = box.centerx - min(count, per_row) * w / 2 + col * w + w / 2
                side = math.acos(min(max((x - box.centerx) / ring, -1), 1)) if ring > 0 else 0
                start = side if col % 2 else -side  # where on the ring its place is
                at = (
                    box.centerx + max(ring, 0) * math.cos(start + turn),
                    y
                    - (row + 1) * h * 0.85
                    + h / 2
                    + 2 * (math.sin(start + turn) - math.sin(start)),
                )
                art = ICE_ART[kind][n % len(ICE_ART[kind])]
                cubes.append((kind, art, at, math.sin(start + turn) > 0))
                n += 1
            y -= -(-count // per_row) * h * 0.85
        return cubes, bands

    def ice_falls(self, now: int) -> list[float]:
        """Each piece of ice being tipped in, in order: how far it has fallen, 0..1 (below 0
        it is still in the scoop or tongs, from 1 it lies in the vessel); empty: no ice tip."""
        tip = self.tip
        if not (tip and tip.ice):
            return []
        t, n = now - tip.start_ns - REACH_NS - TILT_NS, len(CARRIED[tip.ice])
        return [(t - TIP_HOLD_NS * i // n) / ICE_FALL_NS for i in range(n)]

    def _landing(self, kind: str, vessel: str) -> list[tuple[str, tuple[float, float]]]:
        """Where each piece being tipped in comes to lie (its art and scene point): its cube in
        the heap, on the crushed ice's top, or under the shaker's rim (its tin hides it)."""
        offsets = [dx - 30 for dx, _ in CARRIED[kind]]  # spread about the middle
        art = ICE_ART[kind]
        if vessel == "shaker":
            left, right, y, _ = self.rim(vessel)
            return [
                (art[i % len(art)], ((left + right) / 2 + dx, y + 40))
                for i, dx in enumerate(offsets)
            ]
        (cubes, bands), box = self.ice_heap(vessel), self.inside(vessel)
        if kind == "crushed":
            top = bands[-1][0] if bands else box.bottom
            return [(art[0], (box.centerx + dx * 0.6, top + 3)) for dx in offsets]
        mine = [(a, at) for _, a, at, _ in cubes][-len(offsets) :]  # the top layer's
        return mine + [(art[0], (box.centerx, box.top))] * (len(offsets) - len(mine))

    def _draw_ice(self, dst, cam: Camera, vessel: str, now: int) -> None:
        """The ice heaped in a see-through vessel (`ice_heap`); what is being tipped in shows
        as it lands (`_draw_ice_tool` draws it till then)."""
        s, box, assets = cam.scale, self.inside(vessel), self.app.assets
        falls, tip = self.ice_falls(now), self.tip
        coming = tip.ice if falls and tip.vessel == vessel else None
        waiting = sum(f < 1 for f in falls) if coming == "crushed" else 0  # rises as they land
        cubes, bands = self.ice_heap(
            vessel, tip.landed_ul * waiting // len(falls) if waiting else 0
        )
        if coming in ICE_CELL:  # its new cubes, the top layer's last, wait for their pieces
            new = len(cubes) - min(len(falls), len(cubes))
            cubes = cubes[:new] + [c for c, f in zip(cubes[new:], falls) if f >= 1]
        dst.set_clip(cam.rect(box, s))
        tile = assets.image(ICE_ART["crushed"][0], s)
        shift = round(self.ice_turn.get(vessel, 0.0) * box.w / 2 * s) % tile.get_width()
        for top, h in bands:  # its front goes round with the stir as the cubes' do
            rect = cam.rect(pygame.FRect(box.x, top, box.w, h), s)
            for tx in range(rect.x - shift, rect.right, tile.get_width()):
                for ty in range(rect.y, rect.bottom, tile.get_height()):
                    dst.blit(tile, (tx, ty))
        for _, art_id, centre, _ in sorted(cubes, key=lambda c: c[3]):  # the back ones first
            at = _standing(assets.manifest.by_id[art_id], centre)
            dst.blit(assets.image(art_id, s), cam.point(at.topleft, s))
        dst.set_clip(None)

    def _draw_ice_tool(self, dst, cam: Camera, kind: str, at, angle: float, falls, vessel=None):
        """The scoop or tongs for `kind` with its pivot at `at` (scene point), turned `angle`,
        and the ice it carries: each piece in it (its fall below 0), or falling from where it
        left it onto its place in `vessel` (0..1; from 1 the vessel's ice draws it)."""
        s, assets, tool = cam.scale, self.app.assets, ICE_TOOL[kind]
        by_id = assets.manifest.by_id
        if vessel:  # pieces leave at the hold: the tool is over the rim, fully tipped
            hold, held_angle = self._pose(by_id[tool], vessel, 1, 1, -TOOL_TILT)
            landing = self._landing(kind, vessel)
        held, falling = [], []
        for i, ((dx, dy), fall) in enumerate(zip(CARRIED[kind], falls)):
            if fall >= 1:
                continue
            art = landing[i][0] if vessel else ICE_ART[kind][i % len(ICE_ART[kind])]
            if fall < 0:
                point = pygame.Vector2(at) + pygame.Vector2(dx, dy).rotate(-angle)
                held.append((art, i, point, angle))
            else:
                start = pygame.Vector2(hold) + pygame.Vector2(dx, dy).rotate(-held_angle)
                (x, y) = landing[i][1]
                point = (start.x + (x - start.x) * fall, start.y + (y - start.y) * fall * fall)
                falling.append((art, i, point, held_angle * (1 - fall)))

        def pieces(which):
            for art_id, i, point, turn in which:
                if kind == "crushed":
                    image = _clump(assets.image(art_id, s), CLUMP * s, i)
                    pivot = (image.get_width() / 2, image.get_height() / 2)
                else:
                    image, (ax, ay) = assets.image(art_id, s), by_id[art_id].anchor
                    pivot = (ax * image.get_width(), ay * image.get_height())
                blit_tilted(dst, image, pivot, cam.point(point, s), turn)

        image, pivot = assets.image(tool, s), by_id[tool].pivot
        gripped = tool == TONGS  # its jaws over the cube
        if gripped:
            pieces(held)
        blit_tilted(dst, image, (pivot[0] * s, pivot[1] * s), cam.point(at, s), angle)
        if not gripped:
            pieces(held)
        if vessel and not self.vessel_art(vessel)[0].liquid:  # the tin or a cup: under its rim
            dst.set_clip(
                pygame.Rect(0, 0, dst.get_width(), cam.point((0, self.rim(vessel)[2]), s)[1])
            )
        pieces(falling)
        dst.set_clip(None)

    def _draw_well(self, screen, cam: Camera) -> None:
        """The ice heaped in the well, the scoop and tongs resting in front of it (unless in
        hand or in use), the garnishes in their compartments and the glasses in their bins,
        over the work station's painting. What is under the pointer, in hand or on the counter
        is outlined and named."""
        app, visit = self.app, self.visit if self.here else None
        catalogue, by_id = app.catalogue, app.assets.manifest.by_id
        layer, area = self._well_heap()
        screen.blit(layer, cam.point(area.move(0, SCREEN.h).topleft))
        away = {ICE_TOOL[visit.ice]} if visit and visit.ice else set()
        if self.tip and self.tip.ice:
            away.add(self.tip.art)
        for tool, rest in WELL_TOOLS.items():
            if tool not in away:
                art, image = by_id[tool], app.assets.image(tool, WELL_SCALE)
                w, h = image.get_size()
                at = (rest[0] - art.anchor[0] * w, rest[1] + SCREEN.h - art.anchor[1] * h)
                screen.blit(image, cam.point(at))
        spots = [
            (spot, app.t(f"bar.ice.{k}"), visit and visit.ice == k)
            for k, spot in WELL_SPOTS.items()
            if self.has_tool(f"ice:{k}")
        ]
        progress = app.progress
        for g, spot in self.garnish_spots.items():
            if not progress.item(g):  # not open at the level: an empty compartment (T032)
                continue
            spots.append((spot, self._name(catalogue.ingredients[g]), visit and visit.garnish == g))
            box = spot.move(0, SCREEN.h).inflate(-6, -16)  # heaped in its half compartment
            screen.blit(self._garnish_heap(g, box.size), cam.point(box.topleft))
        for kind, spot in PICK_SPOTS.items():  # a few of each, fanned in their half (T017C)
            if not self.has_tool(f"pick:{kind}"):
                continue
            spots.append((spot, app.t(f"bar.pick.{kind}"), visit and visit.pick == kind))
            image = _fitted(app.assets.image(PICK_ART[kind], 2), spot.w, spot.h - 10)
            for turn in (-6, 0, 6):
                fan = pygame.transform.rotate(image, turn)
                at = fan.get_rect(midbottom=(spot.centerx, spot.bottom - 4)).move(0, SCREEN.h)
                screen.blit(fan, cam.point(at.topleft))
        for g, spot in self.glass_spots.items():
            spots.append((spot, self._name(catalogue.glasses[g]), visit and visit.glass_id == g))
            art = by_id[catalogue.glasses[g].asset_id]
            at = _standing(art, (spot.centerx, GLASS_FLOOR)).move(0, SCREEN.h)
            screen.blit(app.assets.image(art.asset_id), cam.point(at.topleft))
        spots += self._draw_bottles(screen, cam, "speed_rack", (0, SCREEN.h))
        band = RACK_FRONT.move(0, SCREEN.h)  # the bins' front, over the bottles in them
        screen.blit(app.assets.image(WELL_BG), cam.point(band.topleft), RACK_FRONT)
        spots += [(door, app.t("bar.fridge"), False) for door in self._doors().values()]
        self._outline(screen, cam, spots, (0, SCREEN.h))

    def _sight(self) -> pygame.Rect:
        """The screen between the panels, open or shrunk: what can be pressed behind them."""
        left, right = self.transcript_rect().right, self.recipe_rect().left
        return pygame.Rect(left, 0, right - left, SCREEN.h)

    def _doors(self) -> dict[str, pygame.Rect]:
        """Each fridge's door at the work station, where the panels leave it in sight."""
        sight = self._sight()
        return {f: d.clip(sight) for f, d in FRIDGE_DOORS.items() if d.colliderect(sight)}

    def _draw_bottles(self, screen, cam: Camera, place: str, offset) -> list[tuple]:
        """The bottles standing in `place` but those fetched to the counter, drawn `offset`
        into the camera's world at its scale (resampled once from their file, T017B); their
        spots (where pressed, named) to outline."""
        catalogue, image, scale, spots = (
            self.app.catalogue,
            self.app.assets.image,
            SHELF_SCALE[place],
            [],
        )
        counter = self.counter_bottles()
        for bottle_id, (art, rect, hit) in self.shelves[place].items():
            if bottle_id in counter or not self.on_shelf(bottle_id):
                continue
            screen.blit(image(art.asset_id, scale), cam.point(rect.move(offset).topleft))
            ingredient = catalogue.ingredients[catalogue.bottles[bottle_id].ingredient_id]
            spots.append((hit, self._name(ingredient), False))
        return spots

    def _outline(self, screen, cam: Camera, spots, offset, above=False) -> None:
        """Outline and name the spot under the pointer, and what is in hand or chosen: named
        inside its foot (a compartment, a bin), or `above` it (a bottle on a shelf); not
        through a panel."""
        pointer, sight = pygame.mouse.get_pos(), self._sight()
        for spot, label, held in spots:
            rect = cam.rect(spot.move(offset))
            if rect.collidepoint(pointer) and sight.collidepoint(pointer) or held:
                pygame.draw.rect(screen, WHISKEY_SOUR, rect, 4, 8)
                at = (rect.centerx, rect.top - 6) if above else (rect.centerx, rect.bottom - 8)
                _tag(screen, self.app.small_font, label, at, sight)

    def _draw_back_bar(self, screen) -> None:
        """The back bar (T017B, D030), as far round as the view has turned: the user's
        painting, its bottles on its shelves at 70% of the counter's scale, the one under the
        pointer outlined and named once the view is at rest."""
        app, cam = self.app, self.back_camera()
        for asset, rect in app.assets.placed(BACK):
            screen.blit(app.assets.image(asset.asset_id), cam.point(rect.topleft))
        spots = self._draw_bottles(screen, cam, BACK, (0, 0))
        if self.turn == self.facing:
            self._outline(screen, cam, spots, (0, 0), above=True)

    def _draw_fridge(self, screen, cam: Camera) -> None:
        """The open fridge, beside the work station (T017B, D030): the left one's juices,
        purées, dairy and coffee, sodas and wines on three shelves; the right one's syrups
        and garnish jars on its top shelf and every glass and cup, kept cold, on its lower
        two; outlined and named as at the work station. Each is its own painting."""
        app, visit = self.app, self.visit if self.here else None
        offset = (FRIDGE_SIDE[self.fridge] * SCREEN.w, SCREEN.h)
        for asset, rect in app.assets.placed(self.fridge):
            screen.blit(app.assets.image(asset.asset_id), cam.point(rect.move(offset).topleft))
        spots = self._draw_bottles(screen, cam, self.fridge, offset)
        glasses = self.fridge_glasses.items() if self.fridge == RIGHT_FRIDGE else ()
        for g, (art, rect, hit) in glasses:
            name = self._name(app.catalogue.glasses[g])
            spots.append((hit, name, visit and visit.glass_id == g))
            image = app.assets.image(art.asset_id, SHELF_SCALE[RIGHT_FRIDGE])
            screen.blit(image, cam.point(rect.move(offset).topleft))
        self._outline(screen, cam, spots, offset, above=True)

    def _garnish_heap(self, garnish: str, size: tuple[int, int]) -> pygame.Surface:
        """Pieces of `garnish` (the user's art) heaped overlapping in its compartment, as
        the small ice is in the well, back ones first: laid out once (T017B round 4)."""
        if garnish not in self._garnish_heaps:
            rng, (w, h) = random.Random(garnish), size
            art = self.app.assets.image(self.app.catalogue.ingredients[garnish].asset_id, 2)
            piece = _fitted(art, round(w * GARNISH_PIECE), round(h * GARNISH_PIECE))
            layer = pygame.Surface(size, pygame.SRCALPHA)
            spots = [
                (rng.uniform(0.3, 0.7) * w, rng.uniform(0.35, 0.7) * h)
                for _ in range(GARNISH_PIECES)
            ]
            for x, y in sorted(spots, key=lambda p: p[1]):
                image = pygame.transform.rotate(piece, rng.uniform(-35, 35))
                layer.blit(image, image.get_rect(center=(x, y)))
            self._garnish_heaps[garnish] = layer
        return self._garnish_heaps[garnish]

    def _well_heap(self) -> tuple[pygame.Surface, pygame.Rect]:
        """The ice heaped in the well's compartments (the user's art, WELL_SCALE× its size at
        the bar, over the painting's), back rows first, and the area it covers in the well's
        scene: laid out once, the same at every visit; the crushed ice only once the level
        has opened it (T032)."""
        crushed_open = self.has_tool("ice:crushed")
        if self._well_ice is None or self._well_ice[2] != crushed_open:
            assets, rng = self.app.assets, random.Random(17)
            area = WELL_SPOTS["big"].unionall(list(WELL_SPOTS.values())).inflate(40, 40)
            layer = pygame.Surface(area.size, pygame.SRCALPHA)

            def put(image, centre, turn):
                image = pygame.transform.rotate(image, turn)
                layer.blit(image, image.get_rect(center=(centre[0] - area.x, centre[1] - area.y)))

            def scaled(asset_id):  # from the 2× art
                w, h = assets.manifest.by_id[asset_id].display
                return _fitted(
                    assets.image(asset_id, 2), round(w * WELL_SCALE), round(h * WELL_SCALE)
                )

            big, small, crushed = (WELL_SPOTS[k] for k in ICE_KINDS)
            for y, xs in ((big.y + 34, (42, 96, 150)), (big.y + 70, (66, 126))):
                for x in xs:
                    put(
                        scaled(ICE_ART["big"][0]),
                        (big.x + x + rng.uniform(-6, 6), y),
                        rng.uniform(-12, 12),
                    )
            spread = [
                (
                    rng.uniform(small.x + 18, small.right - 16),
                    rng.uniform(small.y + 28, small.bottom - 8),
                )
                for _ in range(48)
            ]
            for x, y in sorted(spread, key=lambda p: p[1]):  # back ones first
                put(scaled(rng.choice(ICE_ART["small"])), (x, y), rng.uniform(-40, 40))
            tile = assets.image(ICE_ART["crushed"][0])
            for y in range(crushed.y + 26, crushed.bottom - 6, 9) if crushed_open else ():
                for x in range(crushed.x + 16, crushed.right - 12, 11):
                    clump = _clump(tile, 20, rng.randrange(40))
                    put(clump, (x + rng.uniform(-3, 3), y + rng.uniform(-2, 2)), 0)
            self._well_ice = layer, area, crushed_open
        return self._well_ice[:2]

    def _draw_gauge(self, dst, cam: Camera) -> None:
        """While pouring into the jigger (round 6: only then, as the stir meter while stirring),
        its fill level; the tick marks what the recipe still needs of the bottle."""
        visit, s = self.visit, cam.scale
        if visit.target != "jigger":
            return
        jigger, rect = visit.vessels["jigger"], cam.rect(GAUGE, s)
        pygame.draw.rect(dst, BURNT_COFFEE, rect)
        level = rect.height * min(jigger.total_ul, jigger.capacity_ul) // jigger.capacity_ul
        pygame.draw.rect(dst, WHISKEY_SOUR, (rect.x, rect.bottom - level, rect.width, level))
        added = visit.drink.additions if visit.drink else {}
        need = self._target_ul(visit.bottle) - added.get(visit.bottle, 0)
        if visit.bottle and 0 < need <= jigger.capacity_ul:
            y = rect.bottom - rect.height * need // jigger.capacity_ul
            pygame.draw.line(dst, CHAMPAGNE, (rect.x - 4 * s, y), (rect.right + 3 * s, y), 2 * s)
        pygame.draw.rect(dst, HONEY_GARLIC, rect, s)

    def shaker_offset(self, now: int) -> tuple[int, int] | None:
        """How far the shaker is from its place over the tin. In hand, the point it was grabbed
        by stays under the pointer, anywhere in SHAKE_AREA; set down, it goes back. None: it
        stands on the counter."""
        visit = self.visit
        if visit and visit.shake:
            (x, y), area = self.pointer, SHAKE_AREA
            x, y = min(max(x, area.left), area.right), min(max(y, area.top), area.bottom)
            return x - self.shaker_home.x - self.grip[0], y - self.shaker_home.y - self.grip[1]
        if self._shaker_back:
            start, (dx, dy) = self._shaker_back
            down = 1 - ease(_part(now, start, SHAKE_NS))
            if down > 0:
                return round(dx * down), round(dy * down)
        return None

    def shaker_pose(self, now: int) -> tuple[tuple[float, float], float] | None:
        """The shaker out of its place: the scene point it is held by and its tilt (radians,
        clockwise). In hand it swings about that point; set down, it lands upright. None: it
        stands on the counter."""
        lifted = self.shaker_offset(now)
        if lifted is None:
            return None
        angle = self.swing.angle if self.swing else 0.0
        if not self.visit.shake:  # going back down
            down = 1 - ease(_part(now, self._shaker_back[0], SHAKE_NS))
            angle = math.remainder(angle, math.tau) * down
        (x, y), (gx, gy) = self.shaker_home.topleft, self.grip
        return (x + lifted[0] + gx, y + lifted[1] + gy), angle

    def held_shaker_rect(self, now: int) -> pygame.Rect:
        """Around the shaker in hand, as tilted."""
        (grip, angle), home = self.shaker_pose(now), self.shaker_home
        pivot = pygame.Vector2(home.topleft) + self.grip
        return _turned(self.shaker_rect, pivot, grip, math.degrees(angle))

    def _body(self) -> tuple[int, int, int, int]:
        """The whole shaker's body in its image: x, y, width, height (its hit region)."""
        return tuple(self.app.assets.manifest.by_id[SHAKER].hit)

    def _draw_shake_meter(self, dst, cam: Camera, now: int) -> None:
        """While shaking: how hard, over the last second."""
        shake, s = self.visit.shake, cam.scale
        if shake is None:
            return
        rect = cam.rect(SHAKE_METER, s)
        pygame.draw.rect(dst, BURNT_COFFEE, rect)
        level = round(rect.height * shake.intensity_now(now))
        pygame.draw.rect(dst, WHISKEY_SOUR, (rect.x, rect.bottom - level, rect.width, level))
        pygame.draw.rect(dst, HONEY_GARLIC, rect, s)

    def _draw_stir_guide(self, screen, now: int) -> None:
        """While stirring, on screen: a ring around the vessel to circle the pointer on, the
        turn going on as an arc (the ring lights up once the stir counts, a full turn one
        way), the dead middle, and a meter of how fast it goes round."""
        stir = self.visit.stir if self.here else None
        if stir is None:
            return
        if self.zoom == 1:  # the ring once zoomed in, where the vessel then is
            self._draw_stir_ring(screen, stir)
        pygame.draw.rect(screen, BURNT_COFFEE, STIR_METER)
        level = round(STIR_METER.height * min(stir.turns_per_s(now) / FULL_SPEED, 1.0))
        bar = (STIR_METER.x, STIR_METER.bottom - level, STIR_METER.width, level)
        pygame.draw.rect(screen, WHISKEY_SOUR, bar)
        pygame.draw.rect(screen, HONEY_GARLIC, STIR_METER, 1)

    def _draw_stir_ring(self, screen, stir) -> None:
        """The guides, by the level's band (D052): the ring, the dead middle and the turn's
        arc at beginner levels; the ring and the dead middle at intermediate; none after."""
        guides = band(self.app.catalogue.progression, self.app.level)
        if guides == "advanced":
            return
        lap, counts = stir.lap()
        ring = WHISKEY_SOUR if counts else HONEY_GARLIC
        pygame.draw.circle(screen, ring, stir.centre, STIR_RING, 2)
        pygame.draw.circle(screen, HONEY_GARLIC, stir.centre, DEAD_ZONE, 1)
        if guides == "intermediate":
            return
        if lap and stir.origin_angle is not None:  # pygame's arcs run counter-clockwise, y up
            start, span = -stir.origin_angle, lap * math.tau
            ends = (start - span, start) if stir.direction > 0 else (start, start + span)
            box = pygame.Rect(0, 0, 2 * STIR_RING, 2 * STIR_RING)
            box.center = stir.centre
            pygame.draw.arc(screen, WHISKEY_SOUR, box, *ends, 6)

    def _draw_bottle(self, dst, cam: Camera, surfaces: dict[str, float]) -> None:
        """The bottle brought to the vessel, tilted about its mouth, and its stream."""
        pose = self.bottle_pose()
        if pose is None:
            return
        app, s, (mouth, angle) = self.app, cam.scale, pose
        if asset := self._bottle_art(self.shown):
            pivot = (asset.pivot[0] * s, asset.pivot[1] * s)
            image = app.assets.image(asset.asset_id, s)
            blit_tilted(dst, image, pivot, cam.point(mouth, s), angle)
        if self.flowing():
            color = self._colors()[self.shown]
            self._draw_stream(dst, cam, mouth, self.focus, surfaces, color)

    def _draw_jigger(self, dst, cam: Camera, surfaces: dict[str, float], now: int) -> None:
        """The tipped jigger brought to its vessel, tilted about its rim, emptying; or the
        scoop or tongs tipping ice in."""
        pose = self.jigger_pose(now)
        if pose is None:
            return
        s, (rim, angle), art = cam.scale, pose, self.tip.art
        if self.tip.ice:  # the scoop or tongs, and the ice leaving it
            self._draw_ice_tool(
                dst, cam, self.tip.ice, rim, angle, self.ice_falls(now), self.tip.vessel
            )
            return
        if asset := self._tilting(art):
            pivot = (asset.pivot[0] * s, asset.pivot[1] * s)
            blit_tilted(dst, self.app.assets.image(art, s), pivot, cam.point(rim, s), angle)
        _, tilt, poured = tip_motion(now - self.tip.start_ns)
        if tilt > STREAM_FROM and poured < 1 and not self.tip.ice:
            self._draw_stream(dst, cam, rim, self.tip.vessel, surfaces, self.tip.color)

    def _draw_source(self, dst, cam: Camera, surfaces: dict[str, float], now: int) -> None:
        """The shaker (its strainer on) or mixing glass (a julep strainer on it) brought to
        the glass, tilted about its rim, and what it pours (T017)."""
        pose = self.source_pose()
        if pose is None:
            return
        by_id, s, (rim, angle) = self.app.assets.manifest.by_id, cam.scale, pose
        art, mouth, image = (
            by_id[STRAIN_ART[self.lifted]],
            self._source_mouth(),
            self.app.assets.image,
        )
        at = cam.point(rim, s)
        if self.lifted == "shaker":  # the tin, and its strainer (its top the mouth) on it
            blit_tilted(dst, image(TIN, s), _scaled(mouth, s), at, angle)
            blit_tilted(dst, image(STRAINER, s), _scaled(by_id[STRAINER].pivot, s), at, angle)
        elif self.lifted == "blender":  # its jar, off the base, mirrored: its spout leads
            jar = image(BLENDER, s)
            jar = jar.subsurface((0, 0, jar.get_width(), round(JAR_H * s)))
            blit_tilted(dst, pygame.transform.flip(jar, True, False), _scaled(mouth, s), at, angle)
            self._draw_tilted(dst, cam, rim, angle, mouth, now, "blender")
        else:  # turned so its spout leads, the julep strainer in its rim (pivot at the middle),
            # mirrored too so its handle trails away from the spout
            glass = pygame.transform.flip(image(MIXING_GLASS, s), True, False)
            blit_tilted(dst, glass, _scaled(mouth, s), at, angle)
            self._draw_tilted(dst, cam, rim, angle, mouth, now)
            julep, (x, y, w, h) = by_id[JULEP], art.surface
            middle = (
                julep.display[0] - julep.pivot[0] + mouth[0] - (art.display[0] - x - w / 2),
                julep.pivot[1] + mouth[1] - y - h / 2,
            )
            strainer = pygame.transform.flip(image(JULEP, s), True, False)
            blit_tilted(dst, strainer, _scaled(middle, s), at, angle)
        held = self.visit.vessels[self.lifted].contents
        if self.flowing():
            color = mixed_color(held, self._colors())
            self._draw_stream(dst, cam, rim, self.focus, surfaces, color)

    def _draw_tilted(
        self, dst, cam: Camera, rim, angle: float, mouth, now: int, vessel="mixing_glass"
    ) -> None:
        """The mixing glass's (or blender jar's, T017C) contents as it is tilted over the
        glass, its art mirrored (the spout leads) and turned `angle` about `mouth` (its art's
        pixels) at `rim` (scene): the liquid lies level; the ice slides down against the
        julep strainer (or the jar's lip) once it is past level, and stays there as the
        liquid runs out (T017)."""
        s, assets, held = cam.scale, self.app.assets, self.visit.vessels[vessel]
        art, home = self.vessel_art(vessel)

        def scene(x, y):  # a point of the upright art, mirrored and turned
            offset = pygame.Vector2(art.display[0] - x, y) - pygame.Vector2(mouth)
            return pygame.Vector2(rim) + offset.rotate(-angle)

        if (ul := self.shown_ul(vessel, now)) > 0:
            outline = [scene(x, y) for x, y in art.liquid]
            level = _level(outline, self.wet(vessel, ul))
            part = [cam.point(p, s) for p in _below(outline, level)]
            xs, ys = [x for x, _ in part], [y for _, y in part]
            if len(part) > 2:
                x0, y0 = int(min(xs)), int(min(ys))
                size = (int(max(xs)) - x0 + 2, int(max(ys)) - y0 + 2)
                layer = pygame.Surface(size, pygame.SRCALPHA)
                color = (*mixed_color(held.contents, self._colors()), 200)
                pygame.draw.polygon(layer, color, [(x - x0, y - y0) for x, y in part])
                dst.blit(layer, (x0, y0))
        cubes, bands = self.ice_heap(vessel)
        box = self.inside(vessel).move(-home.x, -home.y)  # in its art's pixels
        slide = min(max((abs(angle) - 60) / 50, 0.0), 1.0)  # from its bottom to its mouth
        flip, tile = box.top + box.bottom, assets.image(ICE_ART["crushed"][0], s)
        for top, h in bands:
            top -= home.y
            top += (flip - 2 * top - h) * slide
            band = pygame.Surface((round(box.w * s), max(round(h * s), 1)), pygame.SRCALPHA)
            for tx in range(0, band.get_width(), tile.get_width()):
                for ty in range(0, band.get_height(), tile.get_height()):
                    band.blit(tile, (tx, ty))
            blit_tilted(dst, band, (0, 0), cam.point(scene(box.right, top), s), angle)
        for _, art_id, (x, y), _ in sorted(cubes, key=lambda c: c[3]):
            x, y = x - home.x, y - home.y
            y += (flip - 2 * y) * slide
            image, (ax, ay) = assets.image(art_id, s), assets.manifest.by_id[art_id].anchor
            pivot = (ax * image.get_width(), ay * image.get_height())
            blit_tilted(dst, image, pivot, cam.point(scene(x, y), s), angle)

    def _draw_stream(self, dst, cam: Camera, mouth, vessel: str, surfaces, color) -> None:
        """Liquid falling from `mouth` into `vessel`: to a see-through vessel's surface, or
        the rim."""
        s = cam.scale
        end = surfaces.get(vessel, self.vessel_rects()[vessel].top + 4)
        top, bottom = cam.point(mouth, s), cam.point((mouth[0], end), s)
        pygame.draw.line(dst, color, top, bottom, 3 * s)

    def _colors(self) -> dict[str, tuple[int, int, int]]:
        colors = {
            i: pygame.Color(d.color or DEFAULT_LIQUID)[:3]
            for i, d in self.app.catalogue.ingredients.items()
        }
        return colors | {WATER: pygame.Color(DEFAULT_LIQUID)[:3]}  # melted ice

    def _target_ul(self, ingredient_id: str | None) -> int:
        return self.visit.targets.get(ingredient_id, 0)

    def _draw_tool_feedback(self, screen, cam: Camera, now: int) -> None:
        """Outline and name what the pointer is on, or what is in hand: the pour view's or the
        stirred vessel, the picked-up jigger or spoon, or the shaker being shaken."""
        app, visit, small = self.app, self.visit, self.app.small_font
        if visit is None or self.down or self.turn:  # the counter is out of sight
            return
        if visit.served and self.here:
            _, glass = self.glass_place()
            label = app.t("bar.served_glass", drink=self._name(visit.recipe))
            _tag(screen, small, label, (cam.rect(glass).centerx, cam.rect(glass).top - 6))
        if visit.target or visit.stir or visit.muddle:  # its label is a status line
            busy = visit.pouring or visit.stir or visit.muddle
            vessel = visit.target or visit.stirring or visit.muddling
            rect = cam.rect(self.vessel_rects()[vessel])
            pygame.draw.rect(screen, WHISKEY_SOUR, rect.inflate(8, 8), 4 if busy else 2, 6)
            if self.shown and self._bottle_art(self.shown) is None:  # no bottle art yet
                mouth, _ = self.bottle_pose()
                name = self._name(app.catalogue.ingredients[self.shown])
                _tag(screen, small, name, cam.point(mouth))
            return
        kind, _, held = (self.router.captured or "").partition(":")
        held = held if kind == "vessel" else None
        if visit.tipping:
            held = "jigger"
        elif visit.spoon:
            held = "spoon"
        elif visit.muddler:
            held = "muddler"
        target = held or self._under_pointer(cam)
        if target is None:
            return
        rect = cam.rect(self.tool_rects()[target])
        if target == "shaker" and visit.shake:  # in hand
            rect = cam.rect(self.held_shaker_rect(now))
        pygame.draw.rect(screen, WHISKEY_SOUR, rect.inflate(8, 8), 4 if held else 2, 6)
        _tag(screen, small, self.tool_label(target, now), (rect.centerx, rect.top - 8))

    def _under_pointer(self, cam: Camera) -> str | None:
        point = cam.to_scene(pygame.mouse.get_pos())
        (dx, dy), aimed = self.aim(), set(self.vessel_rects())
        for name, rect in self.tool_rects().items():
            if rect.collidepoint((point[0] + dx, point[1] + dy) if name in aimed else point):
                return name
        return None

    def tool_label(self, name: str, now: int) -> str:
        app, visit = self.app, self.visit
        if name == "glass" and visit and visit.glass_id is None:
            return app.t("bar.glass_spot")
        if name in app.catalogue.bottles:  # one fetched to the counter: its product (D048)
            return self._name_of(name)
        if name in app.catalogue.ingredients:  # a bottle
            return self._name(app.catalogue.ingredients[name])
        if name == "spoon":
            how = "picked" if visit and visit.spoon else "pick"
            return f"{app.t('bar.prop_spoon')} · {app.t(f'bar.spoon.{how}')}"
        if name == "muddler":  # T017C
            how = "bar.muddler.picked" if visit and visit.muddler else "bar.spoon.pick"
            return f"{app.t('bar.prop_muddler')} · {app.t(how)}"
        held = visit and (
            visit.bottle
            or visit.tipping
            or visit.spoon
            or visit.ice
            or visit.garnish
            or visit.muddler
            or visit.pick
        )
        empty_handed = visit and not held
        if name in MUDDLED_IN and visit and visit.muddler and visit.vessels[name].pieces:
            return f"{self.vessel_name(name)} · {app.t('bar.hold.muddle')}"
        if name == "blender" and visit:  # held, it blends; a click picks it to pour
            blended = app.t("bar.seconds", seconds=_s(visit.mixed_ms(now, Technique.BLEND)))
            parts = [app.t("bar.prop_blender"), app.t("bar.hold.blend"), blended]
            if empty_handed and visit.can_strain("blender"):
                parts.insert(2, app.t("bar.click.strain"))
            return " · ".join(parts)
        if name in STIRRED_IN:
            label = self.vessel_name(name)
            if visit and visit.spoon and visit.vessels[name].total_ul:
                return f"{label} · {app.t('bar.hold.stir')}"
            if empty_handed and not visit.source and visit.can_strain(name):
                return f"{label} · {app.t('bar.click.strain')}"
            return label
        label = app.t(f"bar.prop_{name}")
        if name == "shaker" and visit and visit.shake:  # in hand: all the shaking so far
            shake = visit.shake
            shaking = app.t("bar.shaking", seconds=_s(visit.mixed_ms(now, Technique.SHAKE)))
            if live := shake.live(now):  # how it is being shaken now
                return f"{shaking} · {self.style_text(live, shake.intensity_now(now))}"
            return f"{shaking} · {app.t('bar.shake_hint')}"
        if name == "shaker" and visit:  # open to pour into; closed to shake (D029)
            shaken = app.t("bar.shake_time", seconds=_s(visit.mixed_ms(now, Technique.SHAKE)))
            how = "bar.hold.shake" if visit.shaker_top.strainer.on else "bar.shaker.open"
            parts = [label, app.t(how), shaken]
            if visit.shaker_top.strainer.on and empty_handed and visit.can_strain("shaker"):
                parts.insert(2, app.t("bar.click.strain"))
            return " · ".join(parts)
        if name == "jigger" and visit:
            return f"{label} · {self.jigger_amount()}"
        return label

    def style_text(self, metrics: ShakeMetrics, intensity: float) -> str:
        """How it was shaken: the pattern, its levels if two or more, and how hard."""
        t = self.app.t
        shape, levels, power = style(metrics, intensity)
        parts = [t(f"bar.shake.{shape}"), *([t("bar.shake.levels", n=levels)] if levels else [])]
        return " · ".join([*parts, t(f"bar.shake.{power}")])

    def jigger_amount(self) -> str:
        jigger = self.visit.vessels["jigger"]
        return f"{_ml(jigger.total_ul)}/{jigger.capacity_ul / 1000:g} ml"

    def pour_label(self) -> str:
        """The pour view's label: the jigger shows what it holds; a free pour into the shaker
        or glass shows no amount (D028)."""
        app, visit = self.app, self.visit
        bottle = visit.item and self._name_of(visit.item)
        action = app.t("bar.hold.pour", bottle=bottle) if bottle else app.t("bar.pick_next")
        if visit.source:
            action = app.t("bar.hold.strain")
        label = f"{self.vessel_name(visit.target)} · {action}"
        return f"{label} · {self.jigger_amount()}" if visit.target == "jigger" else label

    def stir_lines(self, now: int) -> list[str]:
        """While stirring: all the stirring so far, and how to stir until it goes round."""
        seconds, turns = self.stir_amount(now)
        lines = [self.app.t("bar.stirring", seconds=seconds, turns=turns)]
        return lines if self.visit.stir.direction else [*lines, self.app.t("bar.stir_hint")]

    def vessel_name(self, vessel: str) -> str:
        if vessel == "glass":
            return self._name(self.app.catalogue.glasses[self._glass_id()])
        return self.app.t(f"bar.prop_{vessel}")

    def _name(self, definition) -> str:
        return getattr(definition.name, self.app.session.language)

    def on_shelf(self, bottle_id: str) -> bool:
        """Whether a bottle (or a garnish's jar) stands in its place: once the level has
        opened its item (T032); until then its spot is empty."""
        catalogue = self.app.catalogue
        item = (
            bottle_id
            if bottle_id in catalogue.items
            else catalogue.bottles[bottle_id].ingredient_id
        )
        return self.app.progress.item(item)

    def _name_of(self, item: str) -> str:
        """An inventory item's or bottle's name: its product's (D048)."""
        return getattr(item_name(self.app.catalogue, item), self.app.session.language)

    def _draw_status(self, screen, now: int) -> None:
        top = 38 + round(UP_SHIFT * ease(self.down))  # under the look-up arrow
        for i, line in enumerate(self.status_lines(now)):
            _tag(screen, self.app.small_font, line, (CENTER_X, top + i * 36))

    def _draw_arrows(self, screen) -> None:
        """Each panel's shrink/expand arrow and the look down/up arrow, which names its key
        under the pointer (D030)."""
        ways = {  # which way each goes when pressed: expanded, shrunk
            "transcript": ("left", "right"),  # to the left edge
            "recipe": ("right", "left"),  # to the right edge
            "field": ("down", "up"),  # to the bottom
        }
        for panel in PANELS:
            _arrow(screen, self.arrow_rect(panel), ways[panel][panel in self.shrunk])
        t = self.app.t
        names = {  # what each of the view's arrows does, named with its key under the pointer
            "look": ("down", t("bar.look_down")) if self.view == SCENE else ("up", None),
            "side:left": ("left", t("bar.turn_left")),
            "side:right": ("right", t("bar.turn_right")),
        }
        if self.view == FRIDGE:  # its one side arrow closes it
            for name, way, key in (("side:left", "left", "←"), ("side:right", "right", "→")):
                names[name] = (way, t("bar.fridge_close", arrow=key))
        for name, rect in self._arrows().items() if not self.book_open else ():
            way, label = names[name]
            _arrow(screen, rect, way)
            if label and rect.collidepoint(pygame.mouse.get_pos()):
                _tag(screen, self.app.small_font, label, rect.midtop)

    def status_lines(self, now: int) -> list[str]:
        """The one-line plates across the top, between the panels."""
        app, visit, name = self.app, self.visit, self.guest_name()
        minutes, seconds = divmod((now - self.opened_ns) // NS_PER_S, 60)
        lines = [app.t("bar.shift_time", time=f"{minutes:02d}:{seconds:02d}")]
        if self.here and visit.target:
            lines.append(self.pour_label())
            if isinstance(visit.pour, Pour) and visit.pour.dry:  # T031
                item = self._name_of(visit.pour.item_id or visit.pour.ingredient_id)
                lines.append(app.t("bar.ran_dry", item=item))
            if visit.pour and visit.pour.spilled_ul:  # the overflow as it happens (D028)
                lines.append(app.t("bar.spilled", ml=_ml(visit.pour.spilled_ul)))
            elif not visit.pour:
                lines.append(app.t("bar.click_away"))
        elif self.here and visit.stir:
            lines += self.stir_lines(now)
        elif self.here and visit.muddle:  # T017C
            lines.append(app.t("bar.muddling", n=self._presses()))
            if not visit.muddle.presses:
                lines.append(app.t("bar.muddle_hint"))
        elif self.here and visit.blend_ns is not None:
            seconds = _s(visit.mixed_ms(now, Technique.BLEND))
            lines.append(app.t("bar.blending", seconds=seconds, share=self.slush()))
        elif self.here and visit.pick:
            pick = app.t(f"bar.pick.{visit.pick}")
            n = len(visit.skewered)
            lines.append(app.t("bar.pick_in_hand", pick=pick, n=n, most=ON_A_PICK))
        elif self.here and visit.ice:  # the scoop or tongs in hand
            lines.append(app.t("bar.ice_in_hand", ice=app.t(f"bar.ice.{visit.ice}")))
        elif self.here and visit.source:
            lines.append(app.t("bar.strain_picked", vessel=self.vessel_name(visit.source)))
        elif self.here and visit.garnish:
            garnish = self._name(app.catalogue.ingredients[visit.garnish])
            lines.append(app.t("bar.garnish_in_hand", garnish=garnish))
        if self.show_state and visit:
            drink = visit.drink.state if visit.drink else DrinkState.EMPTY
            enc, context = visit.encounter, self.router.context
            lines.append(
                app.t("bar.state", phase=enc.phase, drink=drink, talk=enc.talk, input=context)
            )
        pending = visit and visit.encounter.talk is Talk.REQUEST_PENDING and not self.failed
        if self.here and self.app.runner and pending:
            lines.append(app.t("bar.thinking", name=name))  # the AI service's reply on its way
        if self.here and self.app.runner and self.app.ai_state in ("connecting", "unreachable"):
            lines.append(app.t(f"ai.{self.app.ai_state}"))  # a cold start (T026)
        # An expression without a portrait is said in words.
        if self.here and (face := self.face(now)) not in ("neutral", *visit.guest.expressions):
            lines.append(app.t(f"bar.mood.{face}", name=name))
        notice = self.notice
        seconds, how = self.stirred if notice == "bar.stirred" else self.shaken
        if notice == "bar.blended":
            seconds = self.blended
        values = {"name": name, "ml": _ml(self.spilled_ul), "seconds": seconds}
        values |= {"n": self.pressed}  # all the muddling's presses (T017C)
        values |= {"style": how, "turns": how}  # the shake's style or the turns stirred
        values |= {"ice": app.t(f"bar.ice.{self.ice_shown}")}
        values |= {"vessel": self.vessel_name(self.ice_into), "glass": self.vessel_name("glass")}
        if self.garnish_shown:
            values["garnish"] = self._name(app.catalogue.ingredients[self.garnish_shown])
        if self.out_of:
            values["item"] = self._name_of(self.out_of)
        if self.locked:
            values |= {"what": self.locked[0], "level": self.locked[1]}
        if self.tip and notice == self.tip.notice and not tip_motion(now - self.tip.start_ns)[2]:
            notice = None  # a tip's notice waits until the jigger pours
        return lines + [app.t(key, **values) for key in (notice, self.save_notice) if key]

    def _draw_transcript(self, screen) -> None:
        """Newest lines at the bottom, older ones above, scrolled back by the wheel (T021): the
        same rows stay in view as lines arrive, and a plate at its foot goes back to the
        newest, saying when a new line has come. Shrunk, a tab at the left edge, with the
        number of the guest's lines not yet read."""
        app, small, rect = self.app, self.app.small_font, self.transcript_rect()
        screen.blit(_page(rect.size, CHAT_ALPHA, WALNUT[:3]), rect)
        name, lines = self.guest_name(), self.visit.lines if self.visit else []
        entries = [
            (app.t("bar.you", text=line.text), YOU)
            if line.speaker == "you"
            else (app.t("bar.guest", name=name, text=line.text), IVORY)
            for line in lines
        ]
        if self.failed:  # the player chooses below (T026)
            entries.append((app.t(f"bar.ai_failed.{self.failed[2]}", name=name), YOU))
        elif self.visit and self.visit.encounter.talk is Talk.REQUEST_PENDING:
            entries.append((app.t("bar.ai_pending", name=name), IVORY))
        unread = self.visit.unread if self.visit else 0
        if "transcript" in self.shrunk:
            if unread:  # a badge under its arrow
                at = (rect.centerx, self.arrow_rect("transcript").bottom + 20)
                pygame.draw.circle(screen, COGNAC, at, 12)
                count = small.render(str(unread) if unread < 10 else "9+", True, IVORY)
                screen.blit(count, count.get_rect(center=at))
            return
        title = app.font.render(app.t("bar.transcript"), True, BRASS)
        screen.blit(title, (rect.x + PAD, rect.y + PAD))
        width, line_h = rect.width - 2 * PAD, small.get_linesize()
        rows = [(row, color) for text, color in entries for row in _wrapped(small, text, width)]
        top, bottom = rect.y + PAD + title.get_height() + 8, self._foot()
        if self.chat_scroll:  # scrolled back: what is in view stays put
            self.chat_scroll += len(rows) - self._chat_rows
        self._chat_rows = len(rows)
        fits = (bottom - top) // line_h
        self.chat_scroll = min(max(self.chat_scroll, 0), max(len(rows) - fits, 0))
        y = (self.latest_rect().top - 4 if self.chat_scroll else bottom) - line_h  # over it
        for row, color in reversed(rows[: len(rows) - self.chat_scroll]):
            if y < top:
                break
            screen.blit(small.render(row, True, color), (rect.x + PAD, y))
            y -= line_h
        if self.chat_scroll:
            plate = self.latest_rect()
            _plate(screen, plate)
            text = app.t("bar.new_lines" if unread else "bar.latest")
            label = small.render(text, True, IVORY if unread else GOLD)
            screen.blit(label, label.get_rect(center=plate.center))
        for action, plate in self.choice_rects().items():  # after a failed reply (T026)
            _plate(screen, plate)
            label = small.render(app.t(f"bar.ai.{action}"), True, IVORY)
            screen.blit(label, label.get_rect(center=plate.center))

    def _recipe_layout(self) -> list[tuple[pygame.font.Font, tuple, str, str | None, tuple]]:
        """The recipe card's wrapped rows: (font, color, text, ingredient ID, top-left), moved
        up as far as it is scrolled. The first line stops short of the card's arrow."""
        y, rows = 0, []
        for i, (font, color, text, iid) in enumerate(recipe_lines(self.app, self.visit)):
            for row in _card_rows(font, text, CARD_VIEW.w - (0 if i else ARROW + 8)):
                rows.append((font, color, row, iid, y))
                y += font.get_linesize()
        self.card_scroll = min(self.card_scroll, max(0, y - CARD_VIEW.h))  # as content changes
        top = CARD_VIEW.y - self.card_scroll
        return [
            (font, color, row, iid, (CARD_VIEW.x, top + dy)) for font, color, row, iid, dy in rows
        ]

    def _draw_recipe(self, screen) -> None:
        """The chosen recipe on Champagne paper (palette role), as pinned from the recipe book
        (T018). A click on an ingredient picks its bottle. Shrunk, a tab at the right
        edge."""
        card = self.recipe_rect()
        screen.blit(_page(card.size), card)
        if "recipe" in self.shrunk:
            return
        rows = self._recipe_layout()
        screen.set_clip(CARD_VIEW.inflate(2 * PAD - 4, 0))  # scrolled rows stop at its padding
        for font, color, row, _, at in rows:
            name, _, amount = row.partition("\t")
            screen.blit(font.render(name, True, color), at)
            if amount:
                label = font.render(amount, True, color)
                screen.blit(label, label.get_rect(topright=(CARD_VIEW.right, at[1])))
        font, *_, (_, y) = rows[-1]
        most = self.card_scroll + max(0, y + font.get_linesize() - CARD_VIEW.bottom)
        if most:  # it scrolls: rows pass under the arrow; a thin bar shows where it is
            arrow = self.arrow_rect("recipe")
            pygame.draw.rect(screen, PARCHMENT, arrow.inflate(8, 8).clip(_inside(card)))
            top = arrow.bottom + 8
            track = CARD_VIEW.bottom - top
            thumb = max(16, track * CARD_VIEW.h // (CARD_VIEW.h + most))
            y = top + (track - thumb) * self.card_scroll // most
            bar = (card.right - FRAME - 6, y, 3, thumb)
            pygame.draw.rect(screen, BRASS, bar, border_radius=2)
        screen.set_clip(None)


def recipe_lines(
    app: App, visit: Visit | None
) -> list[tuple[pygame.font.Font, tuple[int, int, int], str, str | None]]:
    """The recipe card: the chosen recipe; each ingredient's target (→ marks the picked
    bottle, else ■ once some is in the drink; the amount poured stays hidden, D028); method
    and glass. Targets are the house recipe's: what the guest asked is never shown (D054).
    Once served, what went in
    (D028): each ingredient's ml and how far over (+) or under (-) its target, anything not
    in the recipe, the total, what spilled, how long and hard it was shaken (T015) and how
    long and how many turns it was stirred (T016); then the evaluation (T019): the craft and
    fit scores and each finding with the points it cost. These rows are "name\\tamount",
    the amount right-aligned. The last field is the row's ingredient ID."""
    t, lang, catalogue, small = app.t, app.session.language, app.catalogue, app.small_font

    def called(definition) -> str:
        return getattr(definition.name, lang)

    if visit is None:
        return [
            (small, HONEY_GARLIC, t("bar.recipe_card"), None),
            (small, BALSAMICO, t("bar.no_guest"), None),
        ]
    recipe, drink = visit.recipe, visit.drink
    if recipe is None:  # nothing pinned yet: the player pins one from the book (D057)
        return [
            (small, HONEY_GARLIC, t("bar.recipe_card"), None),
            (small, BALSAMICO, t("bar.no_pin"), None),
        ]
    added = drink.additions if drink else {}
    targets = visit.targets  # the house recipe's: never what the guest asked (D054)
    if visit.served:
        targets |= {iid: 0 for iid in added if iid not in targets}  # not in the recipe

        def against(poured: int, target: int) -> str:
            return f"{_ml(poured)} ({(poured - target) / 1000:+.1f})"

        lines = [
            (app.font, BALSAMICO, called(recipe), None),
            (small, HONEY_GARLIC, f"{t('bar.pour_report')}\tml (±)", None),
        ]
        for iid, target in targets.items():
            row = f"{called(catalogue.ingredients[iid])}\t{against(added.get(iid, 0), target)}"
            lines.append((small, BALSAMICO, row, iid))
        total = against(sum(added.values()), sum(targets.values()))
        spilled = _ml(sum(drink.spills.values()))
        lines += [
            (small, HONEY_GARLIC, f"{t('bar.pour_total')}\t{total}", None),
            (small, HONEY_GARLIC, f"{t('bar.pour_spilled')}\t{spilled}", None),
        ]
        glass = called(catalogue.glasses[drink.glass_id]) if drink.glass_id else "-"
        lines.append((small, HONEY_GARLIC, f"{t('bar.report_glass')}\t{glass}", None))
        if drink.garnishes:  # the glass and garnish (T017)
            names = ", ".join(called(catalogue.ingredients[g]) for g in drink.garnishes)
            lines.append((small, HONEY_GARLIC, f"{t('bar.report_garnish')}\t{names}", None))
        if drink.dropped:  # the pieces dropped in, and how they were muddled (T017C)
            pieces = Counter(drink.dropped).items()
            names = ", ".join(f"{called(catalogue.ingredients[g])} ×{n}" for g, n in pieces)
            lines.append((small, HONEY_GARLIC, f"{t('bar.report_dropped')}\t{names}", None))
        if presses := sum(e.presses or 0 for e in drink.events):
            row = f"{t('bar.report_muddled')}\t{t('bar.presses', n=presses)}"
            lines.append((small, HONEY_GARLIC, row, None))
        if blended := [e for e in drink.events if e.action is Technique.BLEND]:
            seconds = _s(sum(e.end_ms - e.start_ms for e in blended))
            row = f"{t('bar.report_blended')}\t{t('bar.seconds', seconds=seconds)}"
            lines.append((small, HONEY_GARLIC, row, None))
        if drink.dilution_ul:  # melted ice (T017)
            lines.append(
                (small, HONEY_GARLIC, f"{t('bar.report_melted')}\t{_ml(drink.dilution_ul)}", None)
            )
        if shaken := [e for e in drink.events if e.shake]:  # how long and how hard (T015)
            active = sum(e.shake.active_ms for e in shaken)
            power = sum(e.intensity * e.shake.active_ms for e in shaken) / active
            row = (
                f"{t('bar.report_shaken')}	{t('bar.seconds', seconds=_s(active))} · {power:.0%}"
            )
            lines.append((small, HONEY_GARLIC, row, None))
        if stirred := [e for e in drink.events if e.stir]:  # how long and how many turns
            active = sum(e.stir.active_ms for e in stirred)
            turns = _turns(t, sum(e.rotations for e in stirred))
            amount = f"{t('bar.seconds', seconds=_s(active))} · {turns}"
            lines.append((small, HONEY_GARLIC, f"{t('bar.report_stirred')}\t{amount}", None))
        ev = visit.evaluation
        lines += [
            (app.font, BALSAMICO, t("eval.result"), None),
            (small, HONEY_GARLIC, f"{t('eval.craft')}\t{ev.craft}/100", None),
            (small, HONEY_GARLIC, f"{t('eval.fit')}\t{ev.fit}/100", None),
        ]
        for found in ev.findings:
            cost = f"-{found.points}" if found.points else ""
            lines.append((small, BALSAMICO, f"{finding_text(app, found)}\t{cost}", None))
        return lines
    lines = [(small, HONEY_GARLIC, t("bar.recipe_card"), None)]
    lines.append((app.font, BALSAMICO, called(recipe), None))
    named = recipe.brands()  # a line that names its bottle: the bottle's (D052)
    for iid, target in targets.items():
        mark = "→" if iid == visit.bottle else "■" if iid in added else "□"
        row = f"{mark} {target / 1000:g} ml {getattr(item_name(catalogue, named.get(iid, iid)), lang)}"
        lines.append((small, BALSAMICO, row, iid))
    dropped = Counter(drink.dropped if drink else ())
    for g, n in recipe.muddled.items():  # the pieces muddled in (T017C); not a bottle's row
        mark = "■" if dropped[g] >= n else "□"
        piece = t("bar.muddled_row", n=n, garnish=called(catalogue.ingredients[g]))
        lines.append((small, BALSAMICO, f"{mark} {piece}", None))
    finish = [t(f"bar.method.{recipe.method}"), called(catalogue.glasses[recipe.glass_id])]
    if recipe.garnish_id:
        finish.append(called(catalogue.ingredients[recipe.garnish_id]))
    lines.append((small, HONEY_GARLIC, " · ".join(finish), None))
    if asked_style := shake_style(catalogue.progression, recipe, app.level):  # T032
        lines.append((small, HONEY_GARLIC, shake_text(t, asked_style), None))
    return lines


def finding_text(app: App, found: Finding) -> str:
    """A finding of the evaluation in the session's language, its IDs named."""
    lang, catalogue = app.session.language, app.catalogue

    def name(key: str, value):
        if key in ("ingredient", "garnish"):
            return getattr(catalogue.ingredients[value].name, lang)
        if key == "spirits":
            return " / ".join(getattr(catalogue.ingredients[i].name, lang) for i in value)
        if key in ("glass", "want"):
            return getattr(catalogue.glasses[value].name, lang) if value else "-"
        if key in ("recipe", "ordered"):
            return getattr(catalogue.recipes[value].name, lang)
        if key == "vessel":
            return app.t(f"bar.prop_{value}").lower()
        if key == "flavor":
            return app.t(f"flavor.{value}")
        if key == "flavors":
            return " / ".join(app.t(f"flavor.{f}").lower() for f in value)
        if key == "shaken":  # how it was shaken, and the style asked (T032)
            return app.t(f"bar.shake.{value}")
        if key == "style":
            return shake_part(app.t, value)
        if key == "bottle":  # a recipe line's brand (D052)
            return getattr(item_name(catalogue, value), lang)
        if key in ("method", "made"):  # a method asked for, and the one made (T033B)
            return app.t(f"ask.{value}")
        return f"{value:g}" if isinstance(value, float) else value

    return app.t(f"eval.{found.kind}", **{k: name(k, v) for k, v in found.values.items()})


def _card_rows(font: pygame.font.Font, text: str, width: int = CARD_VIEW.w) -> tuple[str, ...]:
    """A recipe card line wrapped to `width`. A "name\\tamount" line keeps its amount
    right-aligned beside the name. Under a name too long for that, a short amount (a
    quarter of the width at most, like a finding's cost) stays on the name's first row, the
    name wrapping beside it; a longer one goes on rows of its own under the name."""
    name, tab, amount = text.partition("\t")
    if not tab:
        return _wrapped(font, text, width)
    beside = font.size(amount)[0]
    if font.size(name)[0] + COLUMN_GAP + beside <= width:
        return (text,)
    if beside <= width // 4:
        first = _wrapped(font, name, width - COLUMN_GAP - beside)[0]
        rest = name.removeprefix(first).strip()  # the rest has the whole width
        return (f"{first}\t{amount}", *(_wrapped(font, rest, width) if rest else ()))
    under = (f"\t{row.strip()}" for row in _wrapped(font, amount, width))
    return (*_wrapped(font, name, width), *under)


@lru_cache(maxsize=1024)
def _wrapped(font: pygame.font.Font, text: str, width: int) -> tuple[str, ...]:
    """Wrapped rows of `text`, cached so a long transcript is not re-measured every frame."""
    return tuple(text[a:b] for a, b in wrap_spans(text, width, lambda s: font.size(s)[0]))


def _scaled(point, s: int) -> tuple[float, float]:
    return point[0] * s, point[1] * s


def _below(points, level: float) -> list[tuple[float, float]]:
    """The part of a polygon under the line y = `level` (y grows down)."""
    part = []
    for a, b in zip(points, [*points[1:], points[0]]):
        if a[1] >= level:
            part.append((a[0], a[1]))
        if (a[1] >= level) != (b[1] >= level):
            part.append((a[0] + (b[0] - a[0]) * (level - a[1]) / (b[1] - a[1]), level))
    return part


def _area(points) -> float:
    pairs = zip(points, [*points[1:], points[0]]) if points else ()
    return abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in pairs)) / 2


def _level(points, fraction: float) -> float:
    """Where a liquid filling `fraction` of a polygon's area settles (scene y): level, however
    the polygon is turned."""
    goal = _area(points) * min(max(fraction, 0.0), 1.0)
    top, bottom = min(y for _, y in points), max(y for _, y in points)
    for _ in range(20):
        mid = (top + bottom) / 2
        top, bottom = (mid, bottom) if _area(_below(points, mid)) > goal else (top, mid)
    return (top + bottom) / 2


def _plate(screen, rect: pygame.Rect) -> None:
    """A walnut button on a brass line, lit gold under the pointer (the recipe book's, D058)."""
    lit = rect.collidepoint(pygame.mouse.get_pos())
    pygame.draw.rect(screen, WALNUT, rect, border_radius=4)
    pygame.draw.rect(screen, GOLD if lit else BRASS, rect, 2 if lit else 1, border_radius=4)


def _inside(rect: pygame.Rect) -> pygame.Rect:
    """A panel's page, inside its frame."""
    return rect.inflate(-2 * FRAME, -2 * FRAME)


@lru_cache(maxsize=16)
def _page(size: tuple[int, int], alpha: int = 255, fill=PARCHMENT[:3]) -> pygame.Surface:
    """A panel drawn as the recipe book (D058): a walnut frame with a brass line round a
    page of `fill` (an RGB tuple, parchment by default), `alpha` see-through, made once per
    size."""
    out = pygame.Surface(size, pygame.SRCALPHA)
    rect = out.get_rect()
    pygame.draw.rect(out, WALNUT, rect, border_radius=8)
    pygame.draw.rect(out, BRASS, rect.inflate(-6, -6), 1, border_radius=6)
    page = _inside(rect)
    pygame.draw.rect(out, (*fill, alpha), page)  # replaces the frame's walnut: see-through
    pygame.draw.rect(out, BRASS, page, 1)
    return out


def _arrow(screen, rect: pygame.Rect, way: str) -> None:
    """A small arrow button pointing `way` (up, down, left or right; code-drawn UI), lit
    under the pointer."""
    _plate(screen, rect)
    c, size = pygame.Vector2(rect.center), min(rect.size) * 0.25
    tip = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}[way]
    ahead, side = pygame.Vector2(tip) * size, pygame.Vector2(tip).rotate(90) * size * 1.3
    pygame.draw.polygon(screen, IVORY, [c + ahead, c - ahead + side, c - ahead - side])


def _tag(screen, font, text: str, midbottom: tuple[int, int], within=STAGE) -> None:
    """A small label on a walnut plate, kept between the panels (`within`), clear of the
    buttons."""
    label = font.render(text, True, IVORY)
    box = label.get_rect(midbottom=midbottom).inflate(16, 8).clamp(within)
    pygame.draw.rect(screen, WALNUT, box, border_radius=4)
    pygame.draw.rect(screen, BRASS, box, 1, border_radius=4)
    screen.blit(label, label.get_rect(center=box.center))


class Results:
    """The end of the night (T030, T033, D053). It opens on the night's summary: each guest
    in the order they came, with the drink and how it went, the conversation, the relationship
    (before → after when it changed) and the XP; then the cash at opening and now, the level
    (or the level-up waiting for the next shift) and what is running low. Details (and back)
    shows every guest's feedback: each one's drink evaluation on the left, their
    conversation's on the right. Under either page, the night's bill (T031): the sales, the tips (once each conversation is judged),
    what the stock used was worth and of that what was wasted, the net and the cash. While a
    conversation is being judged it says so; a failed judgement says why, with Retry (for
    every one another try may help) when another try may work. Leaving (Next shift or Main
    menu) settles a conversation not judged yet as not judged (D044). A side longer than its
    panel scrolls (wheel, its arrows; Page Up/Down the conversation)."""

    def __init__(self, app: App) -> None:
        self.app = app
        shift = app.session.shift
        self.visits = [v for v in app.visits if v.shift == shift]  # the night's, in turn
        self.scroll = {"drink": 0, "talk": 0}  # rows scrolled past
        self.arrows: dict[tuple[str, int], pygame.Rect] = {}  # (panel, way): drawn arrow
        self.pointer = (0, 0)
        self.retry = False
        self.page = "summary"  # or "details" (T033)
        self.buttons = self._buttons()
        self.label_font = load_font(resource_root(), 17)
        # The shift is over, so a reload starts the next one, even after "Main menu".
        self.notice = app.save_game(replace(app.session, shift=shift + 1))

    def results(self) -> list[Result]:
        """The night's results, those its visits have (a visit from before T030 has none)."""
        return [r for v in self.visits if (r := self.app.results.get(v.encounter_id))]

    def _retryable(self) -> list[str]:
        return [v.encounter_id for v in self.visits if self.app.can_retry(v.encounter_id)]

    def _buttons(self) -> ButtonList:
        t = self.app.t
        page = "results.details" if self.page == "summary" else "results.summary"
        items = [("page", t(page)), ("next", t("results.next_shift"))]
        items.append(("menu", t("results.main_menu")))
        if self.retry:
            items.insert(0, ("retry", t("bar.ai.retry")))
        return ButtonList(items, CENTER_X, RESULT_BUTTONS_TOP, 280, 56, 20, across=True)

    def handle(self, event) -> None:
        if event.type == pygame.MOUSEMOTION:
            self.pointer = event.pos
        action = _pressed(self.app, self.buttons, event)
        if action == "retry":
            for eid in self._retryable():
                self.app.judge_again(eid)
        elif action == "page":
            self.page = "details" if self.page == "summary" else "summary"
            self.arrows.clear()  # the panels' scroll arrows are drawn on details only
            self.buttons = self._buttons()
        elif action in ("next", "menu"):
            self.app.settle()
            if action == "next":
                self.app.session.shift += 1
                self.app.go(PreShift(self.app))
            else:
                self.app.session = None
                self.app.go(MainMenu(self.app))
        elif event.type == pygame.MOUSEWHEEL:
            which = "drink" if DRINK_PANEL.collidepoint(self.pointer) else "talk"
            self.scroll[which] -= event.y * 3
        elif event.type == pygame.KEYDOWN and event.key in (pygame.K_PAGEUP, pygame.K_PAGEDOWN):
            self.scroll["talk"] += 5 if event.key == pygame.K_PAGEDOWN else -5
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            for (which, way), rect in self.arrows.items():
                if rect.collidepoint(event.pos):
                    self.scroll[which] += way * 3

    def update(self) -> None:
        retry = bool(self._retryable())
        if retry != self.retry:
            self.retry = retry
            self.buttons = self._buttons()

    def _guest(self, visit: VisitRecord) -> str:
        return getattr(
            self.app.catalogue.characters[visit.character_id].name, self.app.session.language
        )

    def summary_rows(self) -> list[tuple[str, str, str, str, str]]:
        """For each guest of the night, in turn (T033): who; the drink and how it went; the
        conversation (its score and mood, being judged, or not judged); the relationship,
        before → after if its stage changed tonight, else the stage and its bond; the XP."""
        app, t, lang = self.app, self.app.t, self.app.session.language
        p, bands = app.catalogue.progression, app.bands()
        earlier = [v for v in app.visits if v.shift < app.session.shift]
        rows = []
        for visit in self.visits:
            cid, result = visit.character_id, app.results.get(visit.encounter_id)
            drink = t(f"journal.outcome.{visit.outcome.value}")
            if visit.recipe_id:
                drink = f"{getattr(app.catalogue.recipes[visit.recipe_id].name, lang)} · {drink}"
            rapport = result.rapport if result else not_judged("unrecorded")
            if result and result.pending and rapport.why is None:
                talk = t("summary.judging")
            elif rapport.score is None:  # failed (may be tried again) or final
                talk = t("summary.failed" if result and result.pending else "summary.not_judged")
            else:
                mood = t(f"results.mood.{rapport.band}")
                talk = t("results.score", score=rapport.score, mood=mood)
            was = stage_at(p, bond(p, earlier, bands, cid))
            now, points, then = app.stage(cid)
            called = getattr(now.name, lang)
            if was.stage_id != now.stage_id:
                tie = t("summary.stage_up", before=getattr(was.name, lang), after=called)
            elif then is None:
                tie = called
            else:
                tie = t("summary.stage", stage=called, bond=points, next=then)
            xp = result.xp(p) if result else None
            gained = "" if result is None else "…" if xp is None else f"+{xp}"
            rows.append((self._guest(visit), drink, talk, tie, gained))
        return rows

    def summary_lines(self) -> list[str]:
        """The cash at opening and now, the level or the level-up waiting for the next shift,
        and what is running low (T033): what Refill low would buy, of what is open."""
        app, t, lang = self.app, self.app.t, self.app.session.language
        paid = sum(r.sale + (r.tip(app.catalogue.balance) or 0) for r in self.results())
        lines = [t("summary.cash", opening=dollars(app.cash - paid), now=dollars(app.cash))]
        due = level_for(app.catalogue.progression, app.xp)
        lines.append(t("summary.level_up", level=due) if due > app.level else _level_text(app))
        short = [i for i in low_stock(app.catalogue, app.stock) if app.progress.item(i)]
        names = ", ".join(getattr(item_name(app.catalogue, i), lang) for i in short)
        lines.append(t("summary.low", items=names) if short else t("summary.low_none"))
        return lines

    def _draw_summary(self, screen) -> None:
        """The summary page: the guests' table, a rule, then the lines."""
        t, small = self.app.t, self.app.small_font
        pygame.draw.rect(screen, BURNT_COFFEE, SUMMARY, border_radius=8)
        pygame.draw.rect(screen, HONEY_GARLIC, SUMMARY, 2, border_radius=8)
        left, right = SUMMARY.x + RESULT_PAD, SUMMARY.right - RESULT_PAD
        y = SUMMARY.y + RESULT_PAD
        heads = (
            "summary.guest",
            "results.drink",
            "results.talk",
            "summary.bond",
            "results.money.xp",
        )
        rows = self.summary_rows()
        if not rows:  # nobody was served: no table
            screen.blit(small.render(t("results.no_guests"), True, CHAMPAGNE), (left, y))
            y += small.get_linesize()
        ends = (*SUMMARY_COLUMNS[1:], right - left - 70)  # each column's right edge
        for i, cells in enumerate([tuple(t(h) for h in heads), *rows] if rows else ()):
            font = self.label_font if i == 0 else small
            for j, cell in enumerate(cells[:-1]):
                color = WHISKEY_SOUR if i == 0 or j == 0 else CHAMPAGNE
                shown = _fit(font, cell, ends[j] - SUMMARY_COLUMNS[j] - 12)
                screen.blit(font.render(shown, True, color), (left + SUMMARY_COLUMNS[j], y))
            xp = font.render(cells[-1], True, WHISKEY_SOUR if i == 0 else CHAMPAGNE)
            screen.blit(xp, xp.get_rect(topright=(right, y)))
            y += font.get_linesize() + (4 if i == 0 else 10)
        y += 6
        pygame.draw.line(screen, HONEY_GARLIC, (left, y), (right, y))
        y += 14
        for line in self.summary_lines():
            for row in _wrapped(small, line, right - left):
                screen.blit(small.render(row, True, CHAMPAGNE), (left, y))
                y += small.get_linesize()
            y += 8

    def drink_rows(self, width: int) -> list[tuple]:
        """(font, color, row) for each guest's drink, in turn: who, what was served, how it
        went, craft and fit, and each finding with its cost."""
        app, t = self.app, self.app.t
        rows: list[tuple] = []

        def add(font, color, text: str) -> None:
            rows.extend((font, color, row) for row in _card_rows(font, text, width))

        if not self.visits:
            add(app.small_font, CHAMPAGNE, t("results.no_guests"))
        for i, visit in enumerate(self.visits):
            if i:
                rows.append((app.small_font, CHAMPAGNE, ""))
            add(app.small_font, WHISKEY_SOUR, self._guest(visit))
            if visit.recipe_id:
                name = app.catalogue.recipes[visit.recipe_id].name
                add(app.font, CHAMPAGNE, getattr(name, app.session.language))
            add(app.font, WHISKEY_SOUR, t(f"journal.outcome.{visit.outcome.value}"))
            result = app.results.get(visit.encounter_id)
            if drink := result and result.drink:
                add(app.small_font, CHAMPAGNE, f"{t('eval.craft')}\t{drink.craft}/100")
                add(app.small_font, CHAMPAGNE, f"{t('eval.fit')}\t{drink.fit}/100")
                for found in drink.findings:
                    cost = f"-{found.points}" if found.points else ""
                    add(app.small_font, CHAMPAGNE, f"{finding_text(app, found)}\t{cost}")
                if not drink.findings:
                    add(app.small_font, CHAMPAGNE, t("results.no_findings"))
        return rows

    def talk_rows(self, width: int) -> list[tuple]:
        """(font, color, row) for each guest's conversation, in turn: who; being judged; not
        judged and why; or the score and its mood, then each judged area's note and the
        player's line it rests on."""
        app, t = self.app, self.app.t
        small, rows = app.small_font, []

        def add(font, color, text: str) -> None:
            rows.extend((font, color, row) for row in _wrapped(font, text, width))

        for i, visit in enumerate(self.visits):
            if i:
                rows.append((small, CHAMPAGNE, ""))
            add(small, WHISKEY_SOUR, self._guest(visit))
            result = app.results.get(visit.encounter_id)
            rapport = result.rapport if result else not_judged("unrecorded")
            if result and result.pending and rapport.why is None:
                add(app.font, CHAMPAGNE, t("results.judging"))
            elif rapport.score is None:
                failed = result and result.pending  # may still be judged
                add(app.font, CHAMPAGNE, t("results.failed" if failed else "results.not_judged"))
                key = f"results.why.{rapport.why}"
                add(
                    small,
                    CHAMPAGNE,
                    t(key if key in app.strings["en"] else f"bar.ai_failed.{rapport.why}"),
                )
            else:
                mood = t(f"results.mood.{rapport.band}")
                add(app.font, WHISKEY_SOUR, t("results.score", score=rapport.score, mood=mood))
                if result.silence:  # taken off the judged score (T033C, D057)
                    add(small, WHISKEY_SOUR, t("results.silence", points=result.silence))
                for name, judged in rapport.reply:
                    if judged is None:
                        continue
                    rows.append((small, CHAMPAGNE, ""))
                    add(small, WHISKEY_SOUR, t(f"results.area.{name}"))
                    add(small, CHAMPAGNE, judged.note)
                    index = int(judged.evidence[0].rpartition("#")[2])
                    said = _wrapped(small, f"“{visit.lines[index].text}”", width - 40)
                    cut = "…" if len(said) > 1 else ""
                    rows.append((small, HONEY_GARLIC, f"  {said[0].rstrip()}{cut}"))
        if any(r.pending for r in self.results()):
            rows.append((small, CHAMPAGNE, ""))
            add(small, WHISKEY_SOUR, t("results.leave_hint"))
        return rows

    def bill(self) -> list[tuple[str, str]]:
        """(label, amount) across the night's bill (T031, T033): the sales, the tips, the stock
        used, of that wasted, the net and the cash; then the XP the night earned (T032). A tip
        still being judged, and so the net and the XP, as …"""
        app, t, results = self.app, self.app.t, self.results()
        cells = []
        if results:
            tips = [r.tip(app.catalogue.balance) for r in results]
            xps = [r.xp(app.catalogue.progression) for r in results]
            sale, used = sum(r.sale for r in results), sum(r.used for r in results)
            tip = None if None in tips else sum(tips)
            xp = None if None in xps else sum(xps)
            net = None if tip is None else sale + tip - used
            cells = [
                ("sale", dollars(sale)),
                ("tip", "…" if tip is None else dollars(tip)),
                ("used", dollars(-used)),
                ("wasted", dollars(sum(r.wasted for r in results))),
                ("net", "…" if net is None else dollars(net)),
            ]
        cells.append(("cash", dollars(app.cash)))
        if results:
            cells.append(("xp", "…" if xp is None else f"+{xp}"))
        return [(t(f"results.money.{key}"), amount) for key, amount in cells]

    def _draw_bill(self, screen) -> None:
        """The bill's cells side by side, each its label over its amount."""
        pygame.draw.rect(screen, BURNT_COFFEE, BILL, border_radius=8)
        pygame.draw.rect(screen, HONEY_GARLIC, BILL, 2, border_radius=8)
        cells = self.bill()
        w = BILL.w / len(cells)
        for i, (label, amount) in enumerate(cells):
            x = round(BILL.x + w * (i + 0.5))
            if i:
                at = round(BILL.x + w * i)
                pygame.draw.line(screen, HONEY_GARLIC, (at, BILL.y + 10), (at, BILL.bottom - 10))
            text = self.label_font.render(label, True, WHISKEY_SOUR)
            screen.blit(text, text.get_rect(midtop=(x, BILL.y + 6)))
            text = self.app.small_font.render(amount, True, CHAMPAGNE)
            screen.blit(text, text.get_rect(midbottom=(x, BILL.bottom - 4)))

    def _panel(self, screen, which: str, rect: pygame.Rect, title: str, make_rows) -> None:
        """A titled panel of `make_rows(width)`, clear of its scroll arrows; a row with a tab
        has the part after it at the right."""
        app = self.app
        pygame.draw.rect(screen, BURNT_COFFEE, rect, border_radius=8)
        pygame.draw.rect(screen, HONEY_GARLIC, rect, 2, border_radius=8)
        head = app.font.render(title, True, WHISKEY_SOUR)
        screen.blit(head, (rect.x + RESULT_PAD, rect.y + RESULT_PAD))
        top = rect.y + RESULT_PAD + app.font.get_linesize() + 10
        area = pygame.Rect(
            rect.x + RESULT_PAD, top, result_width(rect), rect.bottom - RESULT_PAD - top
        )
        rows = make_rows(area.w)
        most, fits = len(rows), area.h  # most: rows to skip so the last one shows
        while most and fits >= rows[most - 1][0].get_linesize():
            fits -= rows[most - 1][0].get_linesize()
            most -= 1
        top = self.scroll[which] = min(max(self.scroll[which], 0), most)
        y = area.y
        for font, color, row in rows[top:]:
            if y + font.get_linesize() > area.bottom:
                break
            name, _, amount = row.partition("\t")
            screen.blit(font.render(name, True, color), (area.x, y))
            if amount:
                text = font.render(amount, True, color)
                screen.blit(text, text.get_rect(topright=(area.right, y)))
            y += font.get_linesize()
        for way, shown, at in ((-1, top > 0, rect.y + 10), (1, top < most, rect.bottom - 34)):
            self.arrows.pop((which, way), None)
            if shown:
                arrow = self.arrows[which, way] = pygame.Rect(rect.right - 40, at, 28, 24)
                _arrow(screen, arrow, "up" if way < 0 else "down")

    def draw(self, screen) -> None:
        app = self.app
        subtitle = app.t("shift.number", n=app.session.shift)
        _draw_frame(app, screen, app.t("results.title"), subtitle, top=24)
        if self.page == "summary":
            self._draw_summary(screen)
        else:
            self._panel(screen, "drink", DRINK_PANEL, app.t("results.drink"), self.drink_rows)
            self._panel(screen, "talk", TALK_PANEL, app.t("results.talk"), self.talk_rows)
        self._draw_bill(screen)
        self.buttons.draw(screen, app.font)
        _draw_notice(app, screen, self.notice, BILL.bottom + 8)
