"""Authored content contracts (T010, DATA_MODELS): ingredients, glasses, recipes, characters
and offline visit scripts (T013).

Content is JSON and read-only at runtime. Every file has a schema_version and any of the
record lists, so a catalogue can be split across files. build_catalogue() validates each file
strictly (no unknown fields, no silent type coercion), then the rules that span files: unique
IDs and references that resolve. Problems are reported together, each naming the file, record
and field; a file that fails its own checks is left out of the cross-file checks until fixed.
No pygame and no file I/O here: callers pass the text.
"""

import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from functools import cached_property
from typing import Annotated, Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

ID = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$")]  # stable ASCII snake_case
Text = Annotated[str, Field(min_length=1)]
Microliters = Annotated[int, Field(gt=0)]  # 1 ml = 1,000 µl

Category = Literal[
    "spirit",
    "liqueur",
    "wine",
    "bitters",
    "aromatic",
    "juice",
    "syrup",
    "mixer",
    "dairy",
    "egg",
    "garnish",
    "other",
]  # aromatic: flower waters, extracts; other: what fits nowhere else (coffee, sauces)
# Controlled vocabulary, so a guest's dislikes and a recipe's profile can be compared (T019).
Flavor = Literal[
    "sweet", "sour", "bitter", "dry", "citrus", "fruity", "herbal", "floral", "spicy", "smoky",
    "creamy", "nutty", "strong", "light", "refreshing", "savory",
]  # fmt: skip
Ice = Literal["none", "mixing_only", "cubes", "crushed", "blended"]  # blended: slush (T017C)
# Allowlisted expressions (ASSET_SPEC); a portrait per expression is optional art.
Expression = Literal["neutral", "speaking", "thoughtful", "pleased", "concerned", "disappointed"]


class Method(StrEnum):
    """Methods the game implements. Anything else is rejected, never converted (GAME_DESIGN)."""

    SHAKE = "shake"
    STIR = "stir"
    BUILD = "build"
    BLEND = "blend"  # in the blender, its ice blended into slush (T017C)


class Technique(StrEnum):
    MEASURE = "measure"  # pour from a bottle, into the jigger or straight into the drink
    TRANSFER = "transfer"  # tip the jigger into the drink (T014)
    ADD_ICE = "add_ice"
    SHAKE = "shake"
    STIR = "stir"
    STRAIN = "strain"
    GARNISH = "garnish"  # on the glass's rim, or on a cocktail pick in it (T017C)
    SERVE = "serve"
    DROP = "drop"  # a garnish dropped into a vessel, to muddle or to float (T017C)
    MUDDLE = "muddle"  # the muddler pressed on the pieces in a vessel (T017C)
    BLEND = "blend"  # the blender's switch held (T017C)
    TOP = "top"  # poured into the glass last, after mixing: soda, sparkling wine (T039)


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Localized(Record):
    en: Text
    ko: Text


AskKind = Literal["amount", "method", "ice", "garnish", "addition"]
AskWay = Literal[
    *("more", "less", "without", "shake", "stir", "build", "blend", "rocks", "up"),
    *("extra", "another", "splash", "dash"),
]
WAYS: dict[str, tuple[str, ...]] = {  # each kind's ways (D046, D054)
    "amount": ("more", "less", "without"),
    "method": ("shake", "stir", "build", "blend"),
    "ice": ("rocks", "up"),
    "garnish": ("without", "extra", "another"),
    "addition": ("splash", "dash"),
}
MAX_ASKED = 3  # requests about one drink, at most (D054)


class Adjustment(Record):
    """A change the guest asked for to their named drink (T019; its kinds since T033B, D046,
    D054): an `amount` of one of its ingredients (`way` more, less or without, or a script's
    exact `volume_ul`, 0 leaving it out), the `method` (shake, stir, build or blend), the
    `ice` (rocks or up), the `garnish` (without, extra, or `another`: `ingredient_id`), or a
    small `addition` of an ingredient it does not take (a splash or a dash). Whether it fits
    the recipe is checked in systems/requests.py."""

    kind: AskKind = "amount"
    way: AskWay | None = None
    ingredient_id: ID | None = None
    volume_ul: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _shape(self) -> "Adjustment":
        if self.way is not None and self.way not in WAYS[self.kind]:
            raise ValueError(f"a {self.kind} request is {' or '.join(WAYS[self.kind])}")
        named = self.kind in ("amount", "addition") or self.way == "another"
        if named != (self.ingredient_id is not None):
            raise ValueError(
                f"a {self.kind} request {'needs' if named else 'takes no'} ingredient_id"
            )
        if self.kind == "amount" and (self.way is None) == (self.volume_ul is None):
            raise ValueError("an amount is a way (more, less, without) or an exact volume_ul")
        if self.kind != "amount" and (self.way is None or self.volume_ul is not None):
            raise ValueError(f"a {self.kind} request is a way, without volume_ul")
        return self

    @property
    def key(self) -> tuple[str, str | None]:
        """What it changes: two requests about the same thing contradict each other."""
        return self.kind, self.ingredient_id if self.kind in ("amount", "addition") else None


class ScriptLine(Localized):
    """A guest's line and the facts about them it tells the player (T023), and the changes
    to their named drink it asks for (`asks`, T033B): they count from when it is said."""

    reveals: tuple[ID, ...] = ()
    asks: tuple[Adjustment, ...] = ()


class Fact(Record):
    """Something the player can learn about a guest; the journal shows it only once a line
    has revealed it (T023)."""

    fact_id: ID
    text: Localized


class IngredientDefinition(Record):
    ingredient_id: ID
    name: Localized
    category: Category
    abv_fraction: float = Field(ge=0, le=1)
    flavor_tags: tuple[Flavor, ...] = ()
    # The liquid's colour for the code-drawn pour stream and glass contents (T014, D028).
    color: str | None = Field(default=None, pattern=r"^#[0-9a-f]{6}$")
    asset_id: ID | None = None
    provenance: Text


Place = Literal["back_bar", "speed_rack", "left_fridge", "right_fridge"]
SHELVES: dict[str, int] = {  # shelves per place
    "back_bar": 12,
    "speed_rack": 1,
    "left_fridge": 3,
    "right_fridge": 1,
}


class BottleDefinition(Record):
    """A bottle, can or pourer away from the counter (T017B, D030): which ingredient it pours
    and where it stands. A place's shelves hold their bottles in file order. The back bar's
    0-5 are its left half and 6-11 its right: in each, the top shelf left of the pillar, then
    right of it, then the middle shelf's and the bottom's. The right fridge's glasses stand
    below its two shelves. The counter's bottles are each ingredient's own asset_id, placed
    by the bar scene. Each bottle of a liquid is an item of the inventory of its own (D048):
    `name` is its product's (none: its ingredient's, as for a house-made pourer) and `cents`
    what a pack of it costs (none: its category's pack)."""

    bottle_id: ID
    ingredient_id: ID
    asset_id: ID
    place: Place
    shelf: int = Field(default=0, ge=0)
    name: Localized | None = None
    cents: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _on_a_shelf(self) -> "BottleDefinition":
        if self.shelf >= SHELVES[self.place]:
            raise ValueError(f"the {self.place} has shelves 0 to {SHELVES[self.place] - 1}")
        return self


class GlassDefinition(Record):
    glass_id: ID
    name: Localized
    capacity_ul: Microliters
    asset_id: ID | None = None
    provenance: Text


class RecipeIngredient(Record):
    ingredient_id: ID
    volume_ul: Microliters
    top: bool = False  # poured last, into the glass (T039): never shaken, stirred or blended
    bottle_id: ID | None = None  # a brand (D052): only this bottle of the ingredient makes it


class RecipeDefinition(Record):
    recipe_id: ID
    name: Localized
    ingredients: tuple[RecipeIngredient, ...] = Field(min_length=1)
    method: Method
    steps: tuple[Technique, ...] = Field(min_length=1)
    glass_id: ID
    ice: Ice
    garnish_id: ID | None = None
    # Garnish pieces dropped in and muddled, and how many of each (T017C): a Mojito's mint.
    muddled: dict[ID, Annotated[int, Field(gt=0)]] = {}
    flavor_tags: tuple[Flavor, ...] = ()
    unlock_level: int = Field(default=1, ge=1)  # thresholds are illustrative until O009
    variant_of: ID | None = None  # the house recipe this varies; None = it is the house version
    provenance: Text

    @model_validator(mode="after")
    def _consistent(self) -> "RecipeDefinition":
        ids = [item.ingredient_id for item in self.ingredients]
        if len(set(ids)) != len(ids):
            raise ValueError("lists an ingredient twice; combine the quantities")
        # Shaken, stirred and blended drinks need their mixing step. A built drink is made in
        # the glass and may be stirred there (Old Fashioned), but never shaken or blended.
        if self.method is not Method.BUILD and Technique(self.method) not in self.steps:
            raise ValueError(f"method '{self.method}' needs a '{self.method}' step")
        for other in (Technique.SHAKE, Technique.BLEND):
            if other in self.steps and self.method != other:
                raise ValueError(f"a '{other}' step needs method '{other}'")
        if (self.garnish_id is None) == (Technique.GARNISH in self.steps):
            raise ValueError("a garnish_id and a garnish step go together")
        if bool(self.muddled) != (Technique.MUDDLE in self.steps):
            raise ValueError("muddled pieces and a muddle step go together")
        if any(item.top for item in self.ingredients) != (Technique.TOP in self.steps):
            raise ValueError("a top ingredient and a top step go together")
        if all(item.top for item in self.ingredients):
            raise ValueError("every ingredient is a top; something has to be under it")
        if (self.method is Method.BLEND) != (self.ice == "blended"):
            raise ValueError("a blended drink's ice is 'blended', and only a blended drink's")
        return self

    def brands(self) -> dict[str, str]:
        """The lines that name a bottle (D052): ingredient ID -> bottle ID."""
        return {i.ingredient_id: i.bottle_id for i in self.ingredients if i.bottle_id}


class Preferences(Record):
    """What a guest likes. On an Order it holds only what the player has learned (SCORING)."""

    likes: tuple[Flavor, ...] = ()
    dislikes: tuple[Flavor, ...] = ()
    favorite_spirits: tuple[ID, ...] = ()
    avoid: tuple[ID, ...] = ()  # ingredients the guest will not drink


# the lines a visit repeats, which a guest may say in other words (T033C): the script's
# `waiting`, `lingering`, `nudge` and `discarded`, and its reactions by outcome
VARIANTS = Literal[
    "waiting", "lingering", "nudge", "discarded", "pleased", "poor_fit", "poorly_made", "unfinished"
]


class CharacterProfile(Record):
    character_id: ID
    name: Localized
    age_years: int = Field(ge=18)  # adults only (D009)
    appearance: Text
    personality: tuple[Text, ...] = Field(min_length=1)
    voice: Text
    stable_facts: tuple[Fact, ...] = ()
    private_facts: tuple[
        Fact, ...
    ] = ()  # backstory: in the journal only once told, never penalized
    preferences: Preferences = Preferences()
    opening: Localized
    # the guest's own questions for the bartender in a lull (T033C, D057), by the relationship
    # stage (stage ID -> questions: small talk with a stranger, personal with a regular), and
    # the most they ask in a visit (within `Balance.max_questions`): a reserved guest asks less
    curiosity: int = Field(default=0, ge=0)
    questions: dict[ID, tuple[Localized, ...]] = {}
    # the guest's other ways to say the lines a visit repeats (T033C, D057), by the script's
    # field: said in turn after the script's own, never the same twice in a row
    variants: dict[VARIANTS, tuple[Localized, ...]] = {}
    portrait_id: ID  # the neutral portrait
    expressions: dict[Expression, ID] = {}  # other expressions' portraits, when supplied
    provenance: Text

    @model_validator(mode="after")
    def _unique_facts(self) -> "CharacterProfile":
        if len(self.facts) != len(self.stable_facts) + len(self.private_facts):
            raise ValueError("fact_ids must be unique")
        return self

    @property
    def facts(self) -> dict[str, Fact]:
        return {f.fact_id: f for f in (*self.stable_facts, *self.private_facts)}


class Reactions(Record):
    """What the guest says on being served: a drink that fits, one that does not, one that
    fits but is badly made (T019), and one that is not finished (missing ingredients or
    mixing)."""

    pleased: Localized
    poor_fit: Localized
    poorly_made: Localized
    unfinished: Localized


class Greeting(Record):
    """A returning guest's opening line (T028), by how their last visit went."""

    pleased: Localized  # the last drink pleased them: they order it again by name
    otherwise: Localized  # anything else: they order as the script says


class VisitScript(Record):
    """An offline visit (T013): the guest's lines in order, so a visit plays with no network.
    A guest's scripts are numbered by `visit` (T028): the first meeting plays visit 1, each
    return the next one, and the last one again once they run out. A first visit opens with
    the profile's `opening`, a return with `greeting`; `revealed` is what that line tells the
    player, and `adjustments` the changes to a named recipe it asks for (T019). A return may
    need a relationship `stage` with the guest (T032): of a visit's scripts, the one for the
    highest stage the guest has reached plays (systems/visit.py). Each player
    message gets the guest's next line. Served, the guest drinks it over `drink_ms` of game
    time and leaves only once it is finished (T022, B021): at a pause in the talk, as the
    reply once the lines after serving have run out, or a few exchanges later; lines that run
    out while the drink lasts are answered with `lingering`."""

    visit_id: ID
    character_id: ID
    visit: int = Field(default=1, ge=1)  # the guest's nth visit this is for (T028)
    greeting: Greeting | None = None  # a return's opening; required from visit 2
    stage: ID | None = None  # a return's: the relationship stage it needs (T032); None: any
    recipe_id: ID | None = None  # a named order; None asks the player for a recommendation
    revealed: Preferences = Preferences()
    adjustments: tuple[Adjustment, ...] = ()
    before_serving: tuple[ScriptLine, ...] = Field(min_length=1)
    waiting: Localized  # repeated once the lines before serving run out
    discarded: Localized  # said when the player throws the drink out to start again (T020)
    nudge: Localized  # said when a line has waited the reply grace unanswered (T021, T033C)
    reactions: Reactions
    after_serving: tuple[ScriptLine, ...] = ()
    lingering: Localized  # repeated once those run out while the drink lasts (T022)
    drink_ms: int = Field(gt=0)  # how long the served drink lasts: the visit's length (T022)
    farewell: Localized
    provenance: Text

    def asked(self) -> tuple[Adjustment, ...]:
        """Every request the script makes: its order's, then its lines' (T033B)."""
        lines = (*self.before_serving, *self.after_serving)
        return (*self.adjustments, *(a for line in lines for a in line.asks))

    @model_validator(mode="after")
    def _adjusts_a_named_order(self) -> "VisitScript":
        if self.asked() and self.recipe_id is None:
            raise ValueError("adjustments and asks change a named order; set recipe_id")
        if any(line.asks for line in self.after_serving):
            raise ValueError("a line after serving cannot ask for a change to the drink")
        if (self.visit > 1) != (self.greeting is not None):
            raise ValueError("a return (visit 2 on) has a greeting, a first visit none")
        if self.visit == 1 and self.stage is not None:
            raise ValueError("a first visit needs no stage")
        return self


class Pack(Record):
    """How an ingredient category is bought (T031): a bottle of `units` µl, or a bag of
    `units` garnish pieces, for `cents`."""

    units: int = Field(gt=0)
    cents: int = Field(ge=0)


class Balance(Record):
    """Tolerances and point costs of the drink evaluation (T019, systems/evaluation.py),
    how long a guest waits for a reply (T021), when they leave (T022), how the rapport is
    scored (T029) and the bar's money (T031). Provisional until calibrated (O009).
    Volumes in µl; costs in points off 100; a cost "per" something is capped at its
    `_max`; money in whole cents."""

    pass_mark: int = Field(ge=0, le=100)  # craft and fit each need this for "pleased"
    min_mix_ms: int = Field(ge=0)  # shaking or stirring under this leaves it unfinished
    noticeable_ul: int = Field(ge=0)  # an off-recipe ingredient adds its flavours from here
    # craft
    volume_tolerance: float = Field(ge=0)  # share of the target, or
    volume_tolerance_ul: int = Field(ge=0)  # at least this much
    off_target_per_percent: float = Field(ge=0)  # per % of the target past the tolerance
    off_target_max: float = Field(ge=0)
    missing: int = Field(ge=0)
    extra_per_ml: float = Field(ge=0)
    extra_max: float = Field(ge=0)
    spill_grace_ul: int = Field(ge=0)
    spill_per_ml: float = Field(ge=0)
    spill_max: float = Field(ge=0)
    left_grace_ul: int = Field(ge=0)  # left in the shaker or mixing glass
    left_per_ml: float = Field(ge=0)
    left_max: float = Field(ge=0)
    wrong_method: int = Field(ge=0)
    no_ice: int = Field(ge=0)  # shaken or stirred without ice
    min_dilution_shaken: float = Field(ge=0, le=1)  # melted water / the rest, below this
    min_dilution_stirred: float = Field(ge=0, le=1)
    min_dilution_blended: float = Field(ge=0, le=1)  # slush (T017C)
    under_diluted: int = Field(ge=0)
    ice_served_up: int = Field(ge=0)  # ice in the glass of a drink served without
    no_ice_in_glass: int = Field(ge=0)  # none in the glass of a drink on the rocks
    wrong_glass: int = Field(ge=0)
    missing_garnish: int = Field(ge=0)
    wrong_garnish: int = Field(ge=0)  # each garnish that is not the recipe's
    wrong_brand: int = Field(ge=0)  # poured from another bottle than its line names (D052)
    # muddled pieces (T017C): pressed fewer times leaves it unfinished, more over-muddles it
    min_muddle_presses: int = Field(ge=0)
    max_muddle_presses: int = Field(ge=0)
    over_muddled: int = Field(ge=0)
    piece_off: int = Field(ge=0)  # each piece more or fewer than the recipe's, or not in it
    # fit: only what the guest revealed
    wrong_recipe: int = Field(ge=0)  # a named order served as another drink
    avoided: int = Field(ge=0)
    disliked: int = Field(ge=0)  # each disliked flavour
    missing_spirit: int = Field(ge=0)
    no_liked_flavor: int = Field(ge=0)
    # conversation (T021, T033C, D057): the guest's wait for a reply, counted while nothing is
    # typed (below level 8 only with the hands free), before a nudge; after the guest's reply
    # to the player, the quiet before they ask a question of their own; the most of each a visit
    reply_grace_ms: int = Field(ge=0)
    question_after_ms: int = Field(default=15_000, ge=0)
    max_questions: int = Field(default=2, ge=0)
    max_nudges: int = Field(default=1, ge=0)
    # leaving (T022, B021), once the drink is finished: after this long with no message, no
    # reply on its way and nothing typed, or with the reply to this many messages after it
    closing_pause_ms: int = Field(ge=0)
    closing_exchanges: int = Field(ge=1)
    max_unprompted: int = Field(ge=0)  # discard remarks in one visit (nudges too until T033C)
    # rapport (T029, systems/rapport.py): each dimension's weight; fewer dimensions judged than
    # `rapport_min_judged` is not judged; under `rapport_low` a low tip, from `rapport_high` a
    # high one, between them a neutral one
    rapport_attention: int = Field(gt=0)
    rapport_relevance: int = Field(gt=0)
    rapport_boundaries: int = Field(gt=0)
    rapport_continuity: int = Field(gt=0)
    rapport_respect: int = Field(gt=0)
    rapport_min_judged: int = Field(ge=1, le=5)
    rapport_low: int = Field(ge=0, le=100)
    rapport_high: int = Field(ge=0, le=100)
    # money (T031, D047, systems/economy.py): a new game's cash; each category's pack; a menu
    # price is the recipe's ingredients' cost times `markup`, rounded up to `price_step`, at
    # least `min_price`; the tip is a share (%) of it by the rapport's band, `tip_poor_drink`%
    # of that when the drink did not please; Restock buys a pack of what is under
    # `restock_below`% of one
    starting_cash: int = Field(ge=0)
    packs: dict[Category, Pack]
    markup: int = Field(ge=1)
    price_step: int = Field(gt=0)
    min_price: int = Field(ge=0)
    tip_low: int = Field(ge=0, le=100)
    tip_neutral: int = Field(ge=0, le=100)
    tip_high: int = Field(ge=0, le=100)
    tip_poor_drink: int = Field(ge=0, le=100)
    restock_below: int = Field(ge=0, le=100)
    # guests' requests (T033B, D046, D054): a vague "more" and "less" in % of the recipe's
    # amount, a splash and a dash in µl, each (least, most); what an ignored request costs
    # (fit); the most a miss of what was asked costs (craft)
    asked_more: tuple[int, int] = (50, 100)
    asked_less: tuple[int, int] = (25, 50)
    splash_ul: tuple[int, int] = (15_000, 30_000)
    dash_ul: tuple[int, int] = (1_000, 2_000)
    ignored_request: int = Field(default=25, ge=0)
    asked_max: int = Field(default=30, ge=0)
    # the night (T033, D053): the written guests' order of arrival (a guest not listed comes
    # after, by the ID of their first visit), how many come a night (at most all of them),
    # and how long after one leaves the next comes in (game time)
    guest_order: tuple[ID, ...] = ()
    guests_per_shift: int = Field(default=1, ge=1)
    next_guest_ms: int = Field(default=0, ge=0)
    provenance: Text

    @model_validator(mode="after")
    def _bands(self) -> "Balance":
        if self.rapport_low > self.rapport_high:
            raise ValueError("rapport_low is over rapport_high")
        if unpriced := set(get_args(Category)) - self.packs.keys():
            raise ValueError(f"no pack for {sorted(unpriced)}")
        for name in ("asked_more", "asked_less", "splash_ul", "dash_ul"):  # (least, most)
            least, most = getattr(self, name)
            if not 0 <= least <= most:
                raise ValueError(f"{name} is not (least, most) from 0")
        if self.asked_less[1] > 100:
            raise ValueError("asked_less is over 100%: use without")
        return self


# What a level can open besides inventory items and recipes (T032): the bar's tools, each a
# technique of its own. A new one needs its interaction in code first, then one line here.
Tool = Literal["shaker", "mixing_glass", "bar_spoon", "crushed_ice", "muddler", "blender", "picks"]


class ByOutcome(Record):
    """Points for how a visit's drink went (T032)."""

    pleased: int
    poor_fit: int
    poorly_made: int
    unfinished: int
    not_served: int


class ByBand(Record):
    """Points for the conversation's band (T029); not judged is neutral."""

    low: int
    neutral: int
    high: int


class PerBand(Record):
    """A value for each band of levels (T032)."""

    beginner: int = Field(ge=0)
    intermediate: int = Field(ge=0)
    advanced: int = Field(ge=0)


ShakePattern = Literal["up_down", "front_back", "diagonal", "circular"]
Strength = Literal["gentle", "standard", "vigorous"]  # weakest first


class ShakeStyle(Record):
    """How shaken recipes are to be shaken from a level on (T032, D052). It covers each
    shaken recipe that takes one of `takes`, is of `tier` and is one of `recipes`, each only
    if given (None: any). It asks for each part it gives: `strength` at least, `pattern` one
    of, `levels` at least (front/back or diagonal strokes turning at that many heights);
    gentle, levels 0 or 1, or every pattern ask nothing. For each part, the last rule that
    covers a recipe at the level sets it (rules in level order, a level's in file order)."""

    from_level: int = Field(ge=1)
    takes: tuple[ID, ...] | None = None
    tier: int | None = Field(default=None, ge=1, le=3)
    recipes: tuple[ID, ...] | None = None
    strength: Strength | None = None
    pattern: tuple[ShakePattern, ...] | None = None
    levels: int | None = Field(default=None, ge=0)


class Stage(Record):
    """A relationship stage (T032), reached at `bond` points with a guest. `manner`: how a
    guest at this stage talks, for the live dialogue's model (English, like its prompt)."""

    stage_id: ID
    name: Localized
    bond: int = Field(ge=0)
    manner: Text


class Level(Record):
    """A bartender level (T032): the total XP that reaches it, and what it opens. Items are
    the inventory's (D048: bottles by product, else the ingredient). What no level lists
    opens by the rules of systems/progression.py."""

    level: int = Field(ge=1)
    xp: int = Field(ge=0)
    items: tuple[ID, ...] = ()
    tools: tuple[Tool, ...] = ()
    recipes: tuple[ID, ...] = ()


class Progression(Record):
    """Levels, XP, bands and relationships (T032, systems/progression.py). Provisional until
    calibrated (O009)."""

    intermediate_from: int = Field(ge=2)  # the first intermediate level; before it, beginner
    advanced_from: int = Field(ge=3)
    visit_xp: ByOutcome  # XP for the drink
    talk_xp: ByBand  # XP for the conversation
    visit_bond: ByOutcome  # relationship points with the guest, likewise
    talk_bond: ByBand
    stages: tuple[Stage, ...] = Field(min_length=1)
    levels: tuple[Level, ...] = Field(min_length=1)
    shake_styles: tuple[ShakeStyle, ...] = ()
    shake_cost: PerBand  # points for each part of the shake style missed, at a band's levels
    shake_cost_max: PerBand  # at most, a drink
    # silence (T033C, D050, D057): each guest's wait past `silence_after_s` (0: free at the
    # band) costs `silence_cost` points off a judged conversation, at most `silence_cost_max`
    silence_after_s: PerBand = PerBand(beginner=0, intermediate=20, advanced=15)
    silence_cost: PerBand = PerBand(beginner=0, intermediate=5, advanced=5)
    silence_cost_max: PerBand = PerBand(beginner=0, intermediate=15, advanced=20)
    provenance: Text

    @model_validator(mode="after")
    def _ordered(self) -> "Progression":
        if [lv.level for lv in self.levels] != list(range(1, len(self.levels) + 1)):
            raise ValueError("levels must be numbered 1, 2, … in order")
        xp = [lv.xp for lv in self.levels]
        if xp[0] != 0 or any(a >= b for a, b in zip(xp, xp[1:])):
            raise ValueError("level 1 needs 0 XP and each later level more than the one before")
        if not self.intermediate_from < self.advanced_from <= len(self.levels):
            raise ValueError("intermediate_from < advanced_from <= the last level")
        bonds = [s.bond for s in self.stages]
        if bonds[0] != 0 or any(a >= b for a, b in zip(bonds, bonds[1:])):
            raise ValueError("the first stage needs 0 bond and each later stage more")
        if len({s.stage_id for s in self.stages}) != len(self.stages):
            raise ValueError("stage_ids must be unique")
        if any(r.from_level > len(self.levels) for r in self.shake_styles):
            raise ValueError("a shake style's from_level is past the last level")
        return self


class ContentFile(Record):
    schema_version: Literal[1]
    example_only: bool = False  # content/examples: never part of the game's catalogue
    ingredients: tuple[IngredientDefinition, ...] = ()
    glasses: tuple[GlassDefinition, ...] = ()
    recipes: tuple[RecipeDefinition, ...] = ()
    characters: tuple[CharacterProfile, ...] = ()
    visits: tuple[VisitScript, ...] = ()
    bottles: tuple[BottleDefinition, ...] = ()
    balance: Balance | None = None  # in one file only
    progression: Progression | None = None  # in one file only (T032)


ID_FIELDS = {
    "ingredients": "ingredient_id",
    "glasses": "glass_id",
    "recipes": "recipe_id",
    "characters": "character_id",
    "visits": "visit_id",
    "bottles": "bottle_id",
}


@dataclass(frozen=True)
class Catalogue:
    ingredients: dict[str, IngredientDefinition]
    glasses: dict[str, GlassDefinition]
    recipes: dict[str, RecipeDefinition]
    characters: dict[str, CharacterProfile]
    visits: dict[str, VisitScript]
    bottles: dict[str, BottleDefinition] = field(default_factory=dict)
    balance: Balance | None = None  # the game needs one (app.main.load_catalogue)
    progression: Progression | None = None  # likewise (T032)

    @cached_property
    def items(self) -> dict[str, str]:
        """The inventory's items (D048), each with its ingredient, in catalogue order: every
        bottle of a liquid, else the ingredient itself (no bottle pours it, or a garnish,
        counted by the piece whether in a jar or the tray)."""
        bottled: dict[str, list[str]] = {}
        for bid, bottle in self.bottles.items():
            if self.ingredients[bottle.ingredient_id].category != "garnish":
                bottled.setdefault(bottle.ingredient_id, []).append(bid)
        return {item: iid for iid in self.ingredients for item in bottled.get(iid, [iid])}

    @cached_property
    def items_of(self) -> dict[str, list[str]]:
        """Each ingredient's items: its bottles, or itself."""
        out: dict[str, list[str]] = {}
        for item, iid in self.items.items():
            out.setdefault(iid, []).append(item)
        return out


class ContentError(ValueError):
    """Bad authored content. `problems` lists every one, each naming file, record and field."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("\n".join(problems))
        self.problems = problems


def build_catalogue(files: Mapping[str, str | bytes], *, allow_examples=False) -> Catalogue:
    """Validate and merge content files; `files` maps a file name to its JSON text."""
    problems: list[str] = []
    found: dict[str, dict[str, tuple[str, Any]]] = {kind: {} for kind in ID_FIELDS}
    balance: tuple[str, Balance] | None = None
    progression: tuple[str, Progression] | None = None
    for name, text in files.items():
        try:
            content = ContentFile.model_validate_json(text, strict=True)
        except ValidationError as exc:
            raw = _loads(text)
            problems += [f"{name}: {_where(raw, e['loc'])}{e['msg']}" for e in exc.errors()]
            continue
        if content.example_only and not allow_examples:
            problems.append(f"{name}: example_only content is not part of the catalogue")
            continue
        for kind, key in ID_FIELDS.items():
            for record in getattr(content, kind):
                rid = getattr(record, key)
                if rid in found[kind]:
                    first = found[kind][rid][0]
                    problems.append(f"{name}: duplicate {key} {rid!r}, also in {first}")
                else:
                    found[kind][rid] = (name, record)
        if content.balance and balance:
            problems.append(f"{name}: duplicate balance, also in {balance[0]}")
        elif content.balance:
            balance = (name, content.balance)
        if content.progression and progression:
            problems.append(f"{name}: duplicate progression, also in {progression[0]}")
        elif content.progression:
            progression = (name, content.progression)
    catalogue = Catalogue(
        **{k: {i: rec for i, (_, rec) in v.items()} for k, v in found.items()},
        balance=balance and balance[1],
        progression=progression and progression[1],
    )
    problems += [f"{found[kind][rid][0]}: {msg}" for kind, rid, msg in _references(catalogue)]
    if problems:
        raise ContentError(problems)
    return catalogue


def _references(c: Catalogue) -> Iterator[tuple[str, str, str]]:
    """(kind, record id, message) for each reference that does not resolve."""

    def check(iid: str, category: str | None = None) -> str | None:
        item = c.ingredients.get(iid)
        if item is None:
            return f"unknown ingredient {iid!r}"
        if category and item.category != category:
            return f"{iid!r} is a {item.category}, not a {category}"
        return None

    for rid, recipe in c.recipes.items():
        where = f"recipe {rid!r}: "
        for item in recipe.ingredients:
            if problem := check(item.ingredient_id):
                yield "recipes", rid, where + problem
            elif c.ingredients[item.ingredient_id].category == "garnish":
                yield (
                    "recipes",
                    rid,
                    where + f"garnish {item.ingredient_id!r} belongs in garnish_id",
                )
            elif item.bottle_id and (bottle := c.bottles.get(item.bottle_id)) is None:
                yield "recipes", rid, where + f"unknown bottle {item.bottle_id!r}"
            elif item.bottle_id and bottle.ingredient_id != item.ingredient_id:
                yield (
                    "recipes",
                    rid,
                    where + f"bottle {item.bottle_id!r} pours {bottle.ingredient_id!r}, "
                    f"not {item.ingredient_id!r}",
                )
        if recipe.garnish_id and (problem := check(recipe.garnish_id, "garnish")):
            yield "recipes", rid, where + f"garnish_id: {problem}"
        for iid in recipe.muddled:
            if problem := check(iid, "garnish"):
                yield "recipes", rid, where + f"muddled: {problem}"
        if (glass := c.glasses.get(recipe.glass_id)) is None:
            yield "recipes", rid, where + f"unknown glass {recipe.glass_id!r}"
        elif (total := sum(i.volume_ul for i in recipe.ingredients)) > glass.capacity_ul:
            yield (
                "recipes",
                rid,
                (
                    where + f"{total / 1000:g} ml does not fit glass {glass.glass_id!r} "
                    f"({glass.capacity_ul / 1000:g} ml)"
                ),
            )
        if recipe.variant_of is not None:
            if (base := c.recipes.get(recipe.variant_of)) is None:
                yield "recipes", rid, where + f"variant_of: unknown recipe {recipe.variant_of!r}"
            elif base.variant_of is not None:
                yield (
                    "recipes",
                    rid,
                    (
                        where + f"variant_of: {recipe.variant_of!r} is itself a variant; "
                        "point at the house recipe"
                    ),
                )

    def preferences(kind: str, rid: str, where: str, prefs: Preferences):
        for iid in prefs.favorite_spirits:
            if problem := check(iid, "spirit"):
                yield kind, rid, where + f"favorite_spirits: {problem}"
        for iid in prefs.avoid:
            if problem := check(iid):
                yield kind, rid, where + f"avoid: {problem}"

    for bid, bottle in c.bottles.items():
        if problem := check(bottle.ingredient_id):  # a garnish's is its jar
            yield "bottles", bid, f"bottle {bid!r}: {problem}"
        elif bid in c.ingredients and bid != bottle.ingredient_id:  # one inventory item each
            yield "bottles", bid, f"bottle {bid!r}: the ID of another ingredient"
    for cid, character in c.characters.items():
        yield from preferences("characters", cid, f"character {cid!r}: ", character.preferences)
    numbers: dict[str, list[tuple[int, str | None]]] = {}  # (visit, stage) per guest
    for visit in c.visits.values():
        numbers.setdefault(visit.character_id, []).append((visit.visit, visit.stage))
    for vid, visit in c.visits.items():
        where = f"visit {vid!r}: "
        seen = numbers[visit.character_id]
        gaps = sorted({n for n, _ in seen}) != list(range(1, len({n for n, _ in seen}) + 1))
        if gaps or len(set(seen)) != len(seen):  # a visit's scripts differ by stage (T032)
            yield (
                "visits",
                vid,
                where + "the guest's visits must be numbered 1, 2, …, once each for each stage",
            )
        if (guest := c.characters.get(visit.character_id)) is None:
            yield "visits", vid, where + f"unknown character {visit.character_id!r}"
        for line in () if guest is None else (*visit.before_serving, *visit.after_serving):
            for fid in line.reveals:
                if fid not in guest.facts:
                    yield "visits", vid, where + f"reveals unknown fact {fid!r}"
        if visit.recipe_id is not None and visit.recipe_id not in c.recipes:
            yield "visits", vid, where + f"unknown recipe {visit.recipe_id!r}"
        yield from preferences("visits", vid, where + "revealed.", visit.revealed)
        for adjustment in visit.adjustments:
            if problem := check(adjustment.ingredient_id):
                yield "visits", vid, where + f"adjustments: {problem}"


def _loads(text: str | bytes) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return None


def _where(raw: Any, loc: tuple) -> str:
    """'recipes[0] (daiquiri).ingredients[1].volume_ul: ' from a pydantic error location."""
    if not loc:
        return ""
    path = "".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in loc).lstrip(".")
    if len(loc) > 1 and loc[0] in ID_FIELDS and isinstance(loc[1], int):
        try:
            rid = raw[loc[0]][loc[1]][ID_FIELDS[loc[0]]]
        except LookupError, TypeError:
            rid = None
        if isinstance(rid, str):
            head = f"{loc[0]}[{loc[1]}]"
            path = f"{head} ({rid}){path[len(head) :]}"
    return path + ": "
