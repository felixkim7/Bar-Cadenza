"""One offline visit (T013): arrival and greeting, scripted replies, a simplified drink,
serving, the guest's reaction, talk after serving and departure. No pygame, no network.

It drives the T007 encounter tracks, so talking, mixing and serving stay independent: the
player can chat while mixing and after serving. Replies arrive after a short delay of game
time. To pour (T014, B015, systems/pouring.py) the player picks a bottle, then any vessel
on the counter (jigger, shaker or glass), holds to pour and finishes; a full jigger can be
picked up and tipped into a vessel. Every pour and tip is recorded with the amount that
actually went in, whatever the recipe says. Holding the shaker shakes or stirs (simplified
until T015/T016). The reaction is a simple check until the evaluation of T019.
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
from bar_cadenza.systems.pouring import JIGGER_UL, TIN_UL, Pour, Vessel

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
        self.bottle: str | None = None  # the picked bottle (an ingredient ID)
        self.tipping = False  # the full jigger is picked up, to tip into a vessel
        self.target: str | None = None  # the vessel poured into: the pour view is open
        self.pour: Pour | None = None
        self.vessels = {"jigger": Vessel("jigger", JIGGER_UL), "shaker": Vessel("shaker", TIN_UL)}
        self._set_glass()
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
        if self.pour:
            self.pour.update(now_ns)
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
            self._mix_from = self.pour = self.target = None  # nobody waits for it now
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
        self._set_glass()

    def _set_glass(self) -> None:
        """The recipe's glass stands on the counter (choosing a glass: T017)."""
        glass = self.catalogue.glasses[self.recipe.glass_id]
        self.vessels["glass"] = Vessel(glass.glass_id, glass.capacity_ul)

    @property
    def pouring(self) -> bool:
        return self.pour is not None

    def spills(self, vessel: str) -> dict[str, int]:
        """What overflowed `vessel` (jigger, shaker or glass) for this drink, µl per
        ingredient, the pour in progress included."""
        into, totals = self.vessels[vessel], {}
        events = self.drink.events if self.drink else []
        spilled = [(e.ingredient_id, e.spilled_ul) for e in events if e.vessel_id == into.vessel_id]
        if self.pour and self.pour.vessel is into:
            spilled.append((self.pour.ingredient_id, self.pour.spilled_ul))
        for ingredient_id, ul in spilled:
            if ul:
                totals[ingredient_id] = totals.get(ingredient_id, 0) + ul
        return totals

    @property
    def drink_ul(self) -> int:
        """What is in the drink so far: the shaker and the glass (not the jigger)."""
        return self.vessels["shaker"].total_ul + self.vessels["glass"].total_ul

    def pick_bottle(self, ingredient_id: str) -> None:
        """Pick a bottle to pour. Picking it again puts it down; in the pour view, a new
        bottle is brought to the same vessel."""
        self._check_open()
        if ingredient_id not in self.catalogue.ingredients:
            raise ValueError(f"unknown ingredient {ingredient_id!r}")
        if self.pouring:
            return  # both hands are on the pour
        same = ingredient_id == self.bottle and self.target is None
        self.bottle, self.tipping = None if same else ingredient_id, False

    def pick_jigger(self) -> bool:
        """Pick up the jigger to tip it into a vessel; False if it is empty."""
        self._check_open()
        if not self.vessels["jigger"].total_ul:
            return False
        self.bottle, self.tipping = None, True
        return True

    def put_down(self) -> None:
        self.bottle, self.tipping = None, False

    def aim(self, vessel: str) -> None:
        """Bring the picked bottle to `vessel` (any vessel on the counter): the pour view."""
        self._check_open()
        if self.bottle is None:
            raise InvalidTransition("no bottle is picked")
        self.target = vessel

    def start_pour(self, now_ns: int) -> bool:
        """Tilt the bottle over the target and pour; False outside the pour view."""
        self._check_open()
        if self.bottle is None or self.target is None:
            return False
        if not self.pouring:
            self._assemble(now_ns)
            self.pour = Pour(self.bottle, self.vessels[self.target], now_ns)
        return True

    def end_pour(self, now_ns: int) -> int:
        """Set the bottle upright and record what landed; returns the µl spilled."""
        if not self.pouring:
            return 0
        pour, self.pour = self.pour, None
        pour.update(now_ns)
        if pour.poured_ul:
            self._record(
                Technique.MEASURE,
                pour.start_ns // NS_PER_MS,
                now_ns // NS_PER_MS,
                pour.ingredient_id,
                pour.landed_ul,
                spilled=pour.spilled_ul,
                vessel=pour.vessel.vessel_id,
            )
        return pour.spilled_ul

    def finish_pour(self, now_ns: int) -> bool:
        """Leave the pour view and put the bottle back; False if it was not open."""
        self.end_pour(now_ns)
        was_open, self.target = self.target is not None, None
        if was_open:
            self.bottle = None
        return was_open

    def tip(self, vessel: str, now_ns: int) -> int:
        """Tip the picked-up jigger into `vessel`, all at once; returns the µl that went in.
        The pour view opens on that vessel, so the next bottle can be poured straight in."""
        self._check_open()
        if not self.tipping or vessel == "jigger":
            raise InvalidTransition("the jigger is not picked up")
        self.tipping, self.target = False, vessel
        self._assemble(now_ns)
        ms, into, moved = now_ns // NS_PER_MS, self.vessels[vessel], 0
        for ingredient_id, amount in self.vessels["jigger"].empty().items():
            spilled = into.fill(ingredient_id, amount)
            self._record(
                Technique.TRANSFER,
                ms,
                ms,
                ingredient_id,
                amount - spilled,
                spilled=spilled,
                vessel=into.vessel_id,
            )
            moved += amount - spilled
        return moved

    def start_mix(self, now_ns: int) -> bool:
        """Start shaking or stirring; False if the drink is still empty."""
        self._check_open()
        if not self.drink_ul:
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
        """Hand over the drink in its glass; the guest reacts at once. Needs a drink."""
        self._check_open()
        if not self.drink_ul:
            raise InvalidTransition("nothing to serve")
        self.finish_pour(now_ns)
        self.end_mix(now_ns)
        glass = self.vessels["glass"]
        for ingredient_id, amount in self.vessels["shaker"].empty().items():
            glass.fill(ingredient_id, amount)  # ponytail: straining and its spill come in T017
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

    def _assemble(self, now_ns: int) -> None:
        """Back to adding ingredients: start the drink, or stop mixing it."""
        if self.drink is None or self.drink.state is not DrinkState.ASSEMBLING:
            self.end_mix(now_ns)
            self.encounter.move_drink(DrinkState.ASSEMBLING)

    def _record(
        self,
        action: Technique,
        start: int,
        end: int,
        iid=None,
        amount=None,
        spilled=None,
        vessel=None,
    ) -> None:
        drink = self.drink
        drink.record(
            PreparationEvent(
                event_id=f"{drink.drink_id}-e{len(drink.events) + 1}",
                action=action,
                start_ms=start,
                end_ms=end,
                ingredient_id=iid,
                amount_ul=amount,
                spilled_ul=spilled,
                vessel_id=vessel,
            )
        )

    def _guest_says(self, line: Localized) -> None:
        self.lines.append(Line("guest", getattr(line, self.language)))
