"""Independent encounter, drink, conversation and input-context states (T007). No pygame.

Each track has its own transition table instead of one combined enum, so a served drink can
coexist with a waiting conversation and a pending reply with stirring. Commands raise
InvalidTransition for a disallowed move; nothing is silently ignored.

T010 adds the runtime records: a drink's observed preparation events and the guest's order.
"""

from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

from pydantic import Field, model_validator

from bar_cadenza.domain.catalogue import (
    ID,
    MAX_ASKED,
    Adjustment,
    Catalogue,
    Preferences,
    Record,
    Technique,
    Text,
)


class Phase(StrEnum):
    ARRIVING = "arriving"
    ORDERING = "ordering"
    VISITING = "visiting"
    DEPARTING = "departing"
    CLOSED = "closed"


class DrinkState(StrEnum):
    EMPTY = "empty"
    ASSEMBLING = "assembling"
    MIXING = "mixing"
    READY = "ready"
    SERVED = "served"
    DISCARDED = "discarded"


class Talk(StrEnum):
    IDLE = "idle"
    AWAITING_PLAYER = "awaiting_player"
    REQUEST_PENDING = "request_pending"
    RESPONSE_AVAILABLE = "response_available"
    CLOSED = "closed"


class InputContext(StrEnum):
    GAMEPLAY = "gameplay"
    TEXT_ENTRY = "text_entry"
    HANDS_BUSY = "hands_busy"
    MODAL = "modal"


P, D, T = Phase, DrinkState, Talk
PHASE_MOVES = {
    P.ARRIVING: {P.ORDERING, P.DEPARTING},
    P.ORDERING: {P.VISITING, P.DEPARTING},
    P.VISITING: {P.ORDERING, P.DEPARTING},  # a second order is allowed
    P.DEPARTING: {P.CLOSED},
    P.CLOSED: set(),
}
DRINK_MOVES = {
    D.EMPTY: {D.ASSEMBLING},
    D.ASSEMBLING: {D.MIXING, D.READY, D.DISCARDED},
    D.MIXING: {D.ASSEMBLING, D.READY, D.DISCARDED},
    D.READY: {D.ASSEMBLING, D.MIXING, D.SERVED, D.DISCARDED},
    D.SERVED: set(),
    D.DISCARDED: set(),
}
TALK_MOVES = {
    T.IDLE: {T.AWAITING_PLAYER, T.REQUEST_PENDING, T.CLOSED},
    T.AWAITING_PLAYER: {T.REQUEST_PENDING, T.CLOSED},
    T.REQUEST_PENDING: {T.RESPONSE_AVAILABLE, T.AWAITING_PLAYER, T.CLOSED},
    T.RESPONSE_AVAILABLE: {T.AWAITING_PLAYER, T.REQUEST_PENDING, T.CLOSED},
    T.CLOSED: set(),
}
TERMINAL_DRINK = {D.SERVED, D.DISCARDED}
MEASURES = frozenset({"jigger"})  # what is poured into a measure is not in the drink yet


class InvalidTransition(ValueError):
    pass


def _move[S: StrEnum](moves: dict[S, set[S]], current: S, target: S) -> S:
    if target not in moves[current]:
        raise InvalidTransition(f"{current} -> {target}")
    return target


class ShakeMetrics(Record):
    """What a shake did (T015, B016), seen from the bartender's side: up/down on screen is
    up/down, left/right is front/back. A stroke is one throw that turns back; lengths are in
    logical px. Observations only, judged later (T019)."""

    active_ms: int = Field(ge=0)  # time between strokes, pauses left out
    strokes_up_down: int = Field(ge=0)
    strokes_front_back: int = Field(ge=0)
    reach_up_down: float = Field(ge=0)  # mean stroke length
    reach_front_back: float = Field(ge=0)
    circularity: float = Field(ge=0, le=1)  # 1: round loops, 0: straight strokes
    levels: int = Field(ge=0)  # how many heights the front/back strokes turn at
    pattern: Literal["up_down", "front_back", "diagonal", "circular"]  # shaken longest


class StirMetrics(Record):
    """What a stir did (T016, B017) besides its turns (the event's `rotations`): the time spent
    going round, pauses left out, and how often the stirring changed direction. Observations
    only, judged later (T019)."""

    active_ms: int = Field(ge=0)
    reversals: int = Field(ge=0)


class PreparationEvent(Record):
    """One observed action on a drink, in simulation ms. Observations only: recipe targets are
    never copied in as actuals (DATA_MODELS)."""

    event_id: Text
    action: Technique
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)
    ingredient_id: ID | None = None
    amount_ul: int | None = Field(default=None, ge=0)  # what landed in the vessel
    spilled_ul: int | None = Field(default=None, ge=0)  # poured past the brim (T014)
    vessel_id: ID | None = None  # where it went (a pour) or what was stirred
    rotations: float | None = Field(default=None, ge=0)  # stirring: full turns
    intensity: float | None = Field(default=None, ge=0, le=1)  # shaking
    shake: ShakeMetrics | None = None  # shaking (T015)
    stir: StirMetrics | None = None  # stirring (T016)
    ice: Literal["big", "small", "crushed"] | None = None  # adding ice: which (T017)
    source_id: ID | None = None  # straining: the vessel it came from (T017, D031)
    dilution_ul: int | None = Field(default=None, ge=0)  # shaking, stirring, blending: melted
    presses: int | None = Field(default=None, ge=0)  # muddling: presses counted (T017C)
    pick: ID | None = None  # a garnish on a cocktail pick: which pick (T017C)
    item_id: ID | None = None  # a measure: the inventory item it left, its bottle (D048)

    @model_validator(mode="after")
    def _valid(self) -> "PreparationEvent":
        if self.end_ms < self.start_ms:
            raise ValueError("end_ms is before start_ms")
        poured = (Technique.MEASURE, Technique.TRANSFER)
        placed = (Technique.GARNISH, Technique.DROP)
        if self.action in (*poured, *placed) and self.ingredient_id is None:
            raise ValueError(f"a {self.action} event needs ingredient_id")
        if self.action in (*placed, Technique.MUDDLE, Technique.BLEND) and self.vessel_id is None:
            raise ValueError(f"a {self.action} event needs vessel_id")
        if self.action is Technique.MUDDLE and self.presses is None:
            raise ValueError("a muddle event needs presses")
        if self.action in poured and self.amount_ul is None:
            raise ValueError(f"a {self.action} event needs amount_ul")
        if self.action is Technique.ADD_ICE and None in (self.ice, self.amount_ul, self.vessel_id):
            raise ValueError("an add_ice event needs ice, amount_ul and vessel_id")
        needs = (self.ingredient_id, self.amount_ul, self.vessel_id, self.source_id)
        if self.action is Technique.STRAIN and None in needs:
            raise ValueError("a strain event needs ingredient_id, amount_ul, vessel_id, source_id")
        return self


@dataclass(frozen=True)
class Consumption:
    """What a drink used up, served or discarded (T020), for the economy (T031): µl that left
    each bottle (what landed plus what spilled, the jigger's included) by inventory item
    (D048: the bottle, else the ingredient), µl of ice by kind, the garnishes (on the glass
    and dropped in, T017C) and the glass."""

    ingredients: dict[str, int]
    ice: dict[str, int]
    garnishes: tuple[str, ...]
    glass_id: str | None


@dataclass
class Drink:
    """DATA_MODELS PreparedDrink: the drink's state plus its observed events, append only."""

    drink_id: str
    state: DrinkState = DrinkState.EMPTY
    events: list[PreparationEvent] = field(default_factory=list)
    glass_id: str | None = None  # the glass it was served in or thrown out with (T017, T020)

    def record(self, event: PreparationEvent) -> None:
        if self.state in TERMINAL_DRINK:
            raise InvalidTransition(f"drink {self.drink_id} is {self.state}")
        if any(e.event_id == event.event_id for e in self.events):
            raise ValueError(f"drink {self.drink_id} already has event {event.event_id!r}")
        self.events.append(event)

    @property
    def additions(self) -> dict[str, int]:
        """µl per ingredient that went into the drink: poured from a bottle straight into the
        shaker or glass, or tipped in from the jigger. What sits in the jigger is not in it."""
        totals: Counter[str] = Counter()
        for e in self.events:
            poured_in = e.action is Technique.MEASURE and e.vessel_id not in MEASURES
            if poured_in or e.action is Technique.TRANSFER:
                totals[e.ingredient_id] += e.amount_ul
        return dict(totals)

    @property
    def garnishes(self) -> list[str]:
        """The garnishes put on the glass, in order (T017)."""
        return [e.ingredient_id for e in self.events if e.action is Technique.GARNISH]

    @property
    def dropped(self) -> list[str]:
        """The garnish pieces dropped into the drink's vessels, in order (T017C)."""
        return [e.ingredient_id for e in self.events if e.action is Technique.DROP]

    @property
    def dilution_ul(self) -> int:
        """Water melted into the drink by shaking, stirring or blending it with ice (T017)."""
        return sum(e.dilution_ul or 0 for e in self.events)

    @property
    def consumed(self) -> Consumption:
        """What this drink used up (T020). Tipping, straining and melting move what was
        already used, so only bottle pours (measures) and ice count."""
        poured: Counter[str] = Counter()
        ice: Counter[str] = Counter()
        for e in self.events:
            if e.action is Technique.MEASURE:
                poured[e.item_id or e.ingredient_id] += e.amount_ul + (e.spilled_ul or 0)
            elif e.action is Technique.ADD_ICE:
                ice[e.ice] += e.amount_ul
        garnishes = (*self.garnishes, *self.dropped)
        return Consumption(dict(poured), dict(ice), garnishes, self.glass_id)

    @property
    def spills(self) -> dict[str, int]:
        """µl per ingredient that overflowed a vessel, poured from a bottle or the jigger or
        strained (melted water as "water")."""
        totals: Counter[str] = Counter()
        for e in self.events:
            if e.spilled_ul:
                totals[e.ingredient_id] += e.spilled_ul
        return dict(totals)


class InvalidOrder(ValueError):
    pass


class Order(Record):
    """A named order uses a recipe plus explicit adjustments; a recommendation leaves the
    choice to the player (GAME_DESIGN)."""

    order_id: Text
    encounter_id: Text
    kind: Literal["named", "recommendation"]
    recipe_id: ID | None = None
    revealed: Preferences = Preferences()
    adjustments: tuple[Adjustment, ...] = ()

    @model_validator(mode="after")
    def _shape(self) -> "Order":
        if (self.kind == "named") != (self.recipe_id is not None):
            raise ValueError("a named order needs recipe_id and a recommendation has none")
        if self.adjustments and self.kind != "named":
            raise ValueError("only a named order has adjustments")
        keys = [a.key for a in self.adjustments]
        if len(set(keys)) != len(keys):
            raise ValueError("asks for the same change twice")
        if len(keys) > MAX_ASKED:
            raise ValueError(f"more than {MAX_ASKED} requests")
        return self

    def check(self, catalogue: Catalogue, available: Collection[str] | None = None) -> None:
        """Reject IDs the catalogue does not have, and a named recipe that is not `available`
        (locked or out of stock) when that set is given."""
        problems = []
        if self.recipe_id is not None:
            if self.recipe_id not in catalogue.recipes:
                problems.append(f"unknown recipe {self.recipe_id!r}")
            elif available is not None and self.recipe_id not in available:
                problems.append(f"recipe {self.recipe_id!r} is not available")
        mentioned = [a.ingredient_id for a in self.adjustments if a.ingredient_id]
        mentioned += [*self.revealed.favorite_spirits, *self.revealed.avoid]
        problems += [
            f"unknown ingredient {i!r}" for i in mentioned if i not in catalogue.ingredients
        ]
        if problems:
            raise InvalidOrder(f"order {self.order_id}: " + "; ".join(problems))


class Outcome(StrEnum):
    """How a visit's drink went (systems/evaluation.py, T019)."""

    PLEASED = "pleased"
    POOR_FIT = "poor_fit"
    POORLY_MADE = "poorly_made"
    UNFINISHED = "unfinished"
    NOT_SERVED = "not_served"


@dataclass(frozen=True)
class Line:
    speaker: Literal["you", "guest"]
    text: str


@dataclass(frozen=True)
class VisitRecord:
    """A finished visit as it is saved (T013), keyed by its encounter; since T023 with its
    conversation in the save's language and what the player learned (the journal)."""

    encounter_id: str
    shift: int
    character_id: str
    recipe_id: str | None  # what was served; None if nothing was
    outcome: Outcome
    lines: tuple[Line, ...] = ()
    facts: tuple[str, ...] = ()  # the guest's fact IDs told, in order
    told: Preferences = Preferences()  # the tastes the guest told
    mode: str = "offline"  # "live" or "mock": the AI answered (T027); its summary follows
    fact_lines: tuple[tuple[str, int], ...] = ()  # fact ID, the line that told it (T027)


@dataclass
class GuestTurn:
    """A spell of the guest waiting for a reply (T021, B020): from the first line the player
    has not answered to the player's next message, in game time. `silent_ns` counts while
    nothing was typed and, below level 8, the player's hands were free (D050, D057), so typing
    speed and the guest's own thinking (before the line) never count as silence; it brings the
    guest's question or nudge (T033C). A wait the guest lets go to ask a question ends there
    (`ended_ns`). How long each wait ran is what silence costs (systems/rapport.py)."""

    said_ns: int
    read_ns: int | None = None  # first on screen
    started_ns: int | None = None  # the answer's first keystroke (or it was being typed)
    answered_ns: int | None = None  # the player's message sent
    busy_ns: int = 0  # hands busy (a pour, shake or stir held) while it waited
    silent_ns: int = 0
    nudged: bool = False  # the guest has said the script's `nudge`
    reply: bool = False  # opened by the guest's reply to the player's message (T033C)
    ended_ns: int | None = None  # let go: the guest asked a question instead (T033C)


@dataclass
class Encounter:
    """One visit. `revision` changes on every player turn and on close; a reply carrying an
    older revision is stale and is dropped (see ai.jobs.JobRunner.poll)."""

    encounter_id: str
    phase: Phase = Phase.ARRIVING
    talk: Talk = Talk.IDLE
    revision: int = 0
    drinks: list[Drink] = field(default_factory=list)
    turns: list[GuestTurn] = field(default_factory=list)  # the conversation's timing (T021)

    @property
    def closed(self) -> bool:
        return self.phase is Phase.CLOSED

    def move(self, target: Phase) -> None:
        self.phase = _move(PHASE_MOVES, self.phase, target)
        if self.closed:
            self.talk = Talk.CLOSED
            self.revision += 1  # invalidates any late reply

    # Drink track: independent of the conversation.
    def move_drink(self, target: DrinkState) -> Drink:
        """Move the current drink; adding to a served/discarded glass starts a new one."""
        self._open()
        if not self.drinks or self.drinks[-1].state in TERMINAL_DRINK:
            self.drinks.append(Drink(f"{self.encounter_id}-d{len(self.drinks) + 1}"))
        drink = self.drinks[-1]
        drink.state = _move(DRINK_MOVES, drink.state, target)
        return drink

    # Conversation track: independent of the drinks.
    @property
    def can_send(self) -> bool:
        """One dialogue turn in flight at a time; the draft waits, it is not dropped."""
        return Talk.REQUEST_PENDING in TALK_MOVES[self.talk] and not self.closed

    def send_player_turn(self) -> int:
        self._open()
        self.talk = _move(TALK_MOVES, self.talk, Talk.REQUEST_PENDING)
        self.revision += 1
        return self.revision

    def receive_reply(self, revision: int) -> bool:
        """Apply a reply once; False for a stale, duplicate or post-close reply."""
        if revision != self.revision or self.talk is not Talk.REQUEST_PENDING:
            return False
        self.talk = Talk.RESPONSE_AVAILABLE
        return True

    def read_reply(self) -> None:
        self.talk = _move(TALK_MOVES, self.talk, Talk.AWAITING_PLAYER)

    def _open(self) -> None:
        if self.closed:
            raise InvalidTransition(f"encounter {self.encounter_id} is closed")
