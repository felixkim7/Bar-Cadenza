"""One offline visit (T013): arrival and greeting, scripted replies, a simplified drink,
serving, the guest's reaction, talk after serving and departure. No pygame, no network.

It drives the T007 encounter tracks, so talking, mixing and serving stay independent: the
player can chat while mixing and after serving. Replies arrive after a short delay of game
time. Making the drink is simplified until T014-T017: one press pours the recipe's next
ingredient at its recipe volume, and holding the shaker shakes or stirs. The reaction is a
simple check until the evaluation of T019.
"""

from dataclasses import dataclass

from bar_cadenza.domain.catalogue import (
    Catalogue,
    Localized,
    RecipeDefinition,
    Technique,
    VisitScript,
)
from bar_cadenza.domain.encounter import (
    Drink,
    DrinkState,
    Encounter,
    InvalidTransition,
    Order,
    Outcome,
    Phase,
    PreparationEvent,
    VisitRecord,
)
from bar_cadenza.domain.session import Language

NS_PER_MS = 1_000_000
REPLY_DELAY_NS = 1_500 * NS_PER_MS
LEVEL = 1  # ponytail: fixed until levels exist (T032); recipes above it stay locked
# ponytail: a drink counts as mixed after this much shaking/stirring; T015/T016 measure it.
MIN_MIX_MS = 3_000
MIXING = (Technique.SHAKE, Technique.STIR)


def script_for_shift(catalogue: Catalogue, shift: int) -> VisitScript:
    """Guests take turns by shift. With one script, that guest comes every night."""
    scripts = sorted(catalogue.visits.values(), key=lambda v: v.visit_id)
    return scripts[(shift - 1) % len(scripts)]


def encounter_id(shift: int, character_id: str) -> str:
    return f"shift{shift}-{character_id}"


def mixed_ms(drink: Drink | None) -> int:
    events = drink.events if drink else ()
    return sum(e.end_ms - e.start_ms for e in events if e.action in MIXING)


def react(recipe: RecipeDefinition, drink: Drink, order: Order) -> Outcome:
    """Placeholder for the T019 evaluation: is the drink finished, and is it what the guest
    asked for? Only what the guest revealed counts (SCORING)."""
    used = {i.ingredient_id for i in recipe.ingredients}
    mixes = any(t in recipe.steps for t in MIXING)
    if not used <= drink.additions.keys() or (mixes and mixed_ms(drink) < MIN_MIX_MS):
        return Outcome.UNFINISHED
    if order.kind == "named":
        fits = recipe.recipe_id == order.recipe_id
    else:
        p = order.revealed
        fits = (
            not set(p.dislikes) & set(recipe.flavor_tags)
            and not set(p.avoid) & used
            and (not p.favorite_spirits or bool(set(p.favorite_spirits) & used))
        )
    return Outcome.PLEASED if fits else Outcome.POOR_FIT


@dataclass
class Line:
    speaker: str  # "you" or "guest"
    text: str


class Visit:
    """The visit's state; the bar scene draws it and forwards the player's actions. Times are
    simulation nanoseconds. A visit has one drink: after serving, the talk goes on."""

    def __init__(
        self, catalogue: Catalogue, script: VisitScript, shift: int, language: Language
    ) -> None:
        self.catalogue, self.script, self.shift, self.language = catalogue, script, shift, language
        self.guest = catalogue.characters[script.character_id]
        self.encounter = Encounter(encounter_id(shift, self.guest.character_id))
        self.available = [r for r, d in catalogue.recipes.items() if d.unlock_level <= LEVEL]
        eid = self.encounter.encounter_id
        kind = "recommendation" if script.recipe_id is None else "named"
        self.order = Order(
            order_id=f"{eid}-o1",
            encounter_id=eid,
            kind=kind,
            recipe_id=script.recipe_id,
            revealed=script.revealed,
        )
        self.order.check(catalogue, self.available)
        self.recipe_id = script.recipe_id or self.available[0]
        self.lines: list[Line] = []
        self.expression = "neutral"
        self.outcome: Outcome | None = None  # set when served
        self._next_line = 0  # the script's next line for the current stage
        self._reply_due: tuple[int, int] | None = None  # (time, conversation revision)
        self._mix_from: int | None = None
        # The guest arrives, sits down and orders.
        self._guest_says(self.guest.opening)
        self.encounter.read_reply()  # the guest's line is on screen; the player's turn
        self.encounter.move(Phase.ORDERING)

    # --- state the scene reads ---
    @property
    def gone(self) -> bool:
        return self.encounter.closed

    @property
    def served(self) -> bool:
        return self.outcome is not None

    @property
    def drink(self) -> Drink | None:
        return self.encounter.drinks[-1] if self.encounter.drinks else None

    @property
    def recipe(self) -> RecipeDefinition:
        return self.catalogue.recipes[self.recipe_id]

    @property
    def technique(self) -> Technique:
        """Shaken drinks are shaken; the rest are stirred (built drinks in their glass)."""
        return Technique.SHAKE if Technique.SHAKE in self.recipe.steps else Technique.STIR

    @property
    def mixing(self) -> bool:
        return self._mix_from is not None

    def mixed_ms(self, now_ns: int) -> int:
        running = (now_ns - self._mix_from) // NS_PER_MS if self.mixing else 0
        return mixed_ms(self.drink) + running

    @property
    def record(self) -> VisitRecord:
        return VisitRecord(
            self.encounter.encounter_id,
            self.shift,
            self.guest.character_id,
            self.recipe_id if self.served else None,
            self.outcome or Outcome.NOT_SERVED,
        )

    # --- conversation ---
    def say(self, text: str, now_ns: int) -> None:
        """The player's message; the guest's reply comes after REPLY_DELAY_NS of game time."""
        revision = self.encounter.send_player_turn()
        self.lines.append(Line("you", text))
        self._reply_due = (now_ns + REPLY_DELAY_NS, revision)

    def update(self, now_ns: int) -> None:
        if self._reply_due is None or now_ns < self._reply_due[0]:
            return
        revision, self._reply_due = self._reply_due[1], None
        if not self.encounter.receive_reply(revision):
            return  # stale: the guest has left
        self.encounter.read_reply()
        lines = self.script.after_serving if self.served else self.script.before_serving
        if self._next_line < len(lines):
            self._guest_says(lines[self._next_line])
            self._next_line += 1
        elif not self.served:
            self._guest_says(self.script.waiting)
        else:
            self.leave()

    def leave(self) -> VisitRecord:
        """The guest says goodbye and goes; the visit is over. Closing the bar ends it this way too."""
        if not self.gone:
            self._guest_says(self.script.farewell)
            self._mix_from = None  # nobody is waiting for that drink now
            self.encounter.move(Phase.DEPARTING)
            self.encounter.move(Phase.CLOSED)
        return self.record

    # --- the drink ---
    def next_recipe(self) -> None:
        """Choose the next unlocked recipe; only before the first ingredient goes in."""
        if self.drink is not None:
            raise InvalidTransition("the drink is already started")
        i = self.available.index(self.recipe_id)
        self.recipe_id = self.available[(i + 1) % len(self.available)]

    def add_next(self, now_ns: int) -> str | None:
        """Pour the recipe's next missing ingredient at its recipe volume. Returns its ID, or
        None when everything is in."""
        self._check_open()
        added = self.drink.additions if self.drink else {}
        item = next((i for i in self.recipe.ingredients if i.ingredient_id not in added), None)
        if item is None:
            return None
        if self.drink is None or self.drink.state is not DrinkState.ASSEMBLING:
            self.end_mix(now_ns)
            self.encounter.move_drink(DrinkState.ASSEMBLING)
        ms = now_ns // NS_PER_MS
        self._record(Technique.MEASURE, ms, ms, item.ingredient_id, item.volume_ul)
        return item.ingredient_id

    def start_mix(self, now_ns: int) -> bool:
        """Start shaking or stirring; False if nothing is in the glass yet."""
        self._check_open()
        if self.drink is None:
            return False
        if not self.mixing:
            self.encounter.move_drink(DrinkState.MIXING)
            self._mix_from = now_ns
        return True

    def end_mix(self, now_ns: int) -> None:
        if not self.mixing:
            return
        start, self._mix_from = self._mix_from, None
        self._record(self.technique, start // NS_PER_MS, now_ns // NS_PER_MS)
        self.encounter.move_drink(DrinkState.READY)

    def serve(self, now_ns: int) -> Outcome:
        """Hand over the drink; the guest reacts at once. Needs something in the glass."""
        self._check_open()
        if self.drink is None:
            raise InvalidTransition("nothing to serve")
        self.end_mix(now_ns)
        if self.drink.state is not DrinkState.READY:
            self.encounter.move_drink(DrinkState.READY)
        self._record(Technique.SERVE, now_ns // NS_PER_MS, now_ns // NS_PER_MS)
        drink = self.encounter.move_drink(DrinkState.SERVED)
        self.outcome = react(self.recipe, drink, self.order)
        self.expression = "pleased" if self.outcome is Outcome.PLEASED else "disappointed"
        self._guest_says(getattr(self.script.reactions, self.outcome.value))
        self._next_line = 0
        self.encounter.move(Phase.VISITING)
        return self.outcome

    # --- helpers ---
    def _check_open(self) -> None:
        if self.served or self.gone:
            raise InvalidTransition("this visit's drink is already served")

    def _record(self, action: Technique, start: int, end: int, iid=None, amount=None) -> None:
        drink = self.drink
        drink.record(
            PreparationEvent(
                event_id=f"{drink.drink_id}-e{len(drink.events) + 1}",
                action=action,
                start_ms=start,
                end_ms=end,
                ingredient_id=iid,
                amount_ul=amount,
            )
        )

    def _guest_says(self, line: Localized) -> None:
        self.lines.append(Line("guest", getattr(line, self.language)))
