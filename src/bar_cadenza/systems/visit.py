"""One offline visit (T013): arrival and greeting, scripted replies, a simplified drink,
serving, the guest's reaction, talk after serving and departure. No pygame, no network.

It drives the T007 encounter tracks, so talking, mixing and serving stay independent: the
player can chat while mixing and after serving. Replies arrive after a short delay of game
time. To pour (T014, B015, systems/pouring.py) the player picks a bottle, then any vessel
on the counter (jigger, shaker or glass), holds to pour and finishes; a full jigger can be
picked up and tipped into a vessel. Every pour and tip is recorded with the amount that
actually went in, whatever the recipe says. Holding the shaker and moving the pointer
shakes it (T015, B016, systems/shaking.py), whatever the recipe says, once its strainer
and cap are on (D029): the shaker is closed to shake and open to pour into, and serving
takes its cap off. With the bar spoon picked, holding the mixing glass or the glass and
circling the pointer around it stirs it (T016, B017, systems/stirring.py); let go, the
spoon goes back. Serving pours the shaker and the mixing glass into the glass. The
reaction is a simple check until the evaluation of T019.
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
from bar_cadenza.systems.pouring import JIGGER_UL, MIXING_GLASS_UL, TIN_UL, Pour, Vessel
from bar_cadenza.systems.shaking import Shake, ShakerTop
from bar_cadenza.systems.stirring import Stir

NS_PER_MS = 1_000_000
REPLY_DELAY_NS = 1_500 * NS_PER_MS
LEVEL = 1  # ponytail: fixed until levels exist (T032); recipes above it stay locked
# ponytail: a drink counts as mixed after this much shaking (strokes, not holding) or
# stirring (going round, not holding); T019 judges how it was done.
MIN_MIX_MS = 3_000
MIXING = (Technique.SHAKE, Technique.STIR)
STIRRED_IN = ("mixing_glass", "glass")  # the spoon goes into these
SERVED_FROM = ("shaker", "mixing_glass")  # serving pours these into the glass


def script_for_shift(catalogue: Catalogue, shift: int) -> VisitScript:
    """Guests take turns by shift. With one script, that guest comes every night."""
    scripts = sorted(catalogue.visits.values(), key=lambda v: v.visit_id)
    return scripts[(shift - 1) % len(scripts)]


def encounter_id(shift: int, character_id: str) -> str:
    return f"shift{shift}-{character_id}"


def mixed_ms(drink: Drink | None, technique: Technique | None = None) -> int:
    """How long the drink was shaken and stirred (actually shaking or going round), or only
    `technique`."""
    events = drink.events if drink else ()
    return sum(
        e.shake.active_ms if e.shake else e.stir.active_ms if e.stir else e.end_ms - e.start_ms
        for e in events
        if e.action in MIXING and technique in (None, e.action)
    )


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
        self.shake: Shake | None = None  # the shaker is held to shake
        self.stir: Stir | None = None  # a vessel is held to stir, the spoon in it
        self.stirring: str | None = None  # which one
        self.spoon = False  # the bar spoon is picked, to stir with
        self.bottle: str | None = None  # the picked bottle (an ingredient ID)
        self.tipping = False  # the full jigger is picked up, to tip into a vessel
        self.target: str | None = None  # the vessel poured into: the pour view is open
        self.pour: Pour | None = None
        self.vessels = {
            "jigger": Vessel("jigger", JIGGER_UL),
            "shaker": Vessel("shaker", TIN_UL),
            "mixing_glass": Vessel("mixing_glass", MIXING_GLASS_UL),
        }
        self.shaker_top = ShakerTop()  # open: the strainer and cap beside the tin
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

    def can_pour_into(self, vessel: str, now_ns: int) -> bool:
        """The shaker takes a pour or a tipped jigger only while it is open (D029)."""
        return vessel != "shaker" or self.shaker_top.is_open(now_ns)

    @property
    def mixing(self) -> bool:
        return self.shake is not None or self.stir is not None

    def mixed_ms(self, now_ns: int, technique: Technique | None = None) -> int:
        """Shaking and stirring so far, the one in progress included."""
        running = 0
        if self.shake and technique in (None, Technique.SHAKE):
            running = self.shake.active_ms
        elif self.stir and technique in (None, Technique.STIR):
            running = self.stir.active_ms
        return mixed_ms(self.drink, technique) + running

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
            self.shake = self.stir = self.pour = self.target = None  # nobody waits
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
        """What overflowed `vessel` for this drink, µl per ingredient, the pour in progress
        included."""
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
        """What is in the drink so far: everywhere but the jigger."""
        return sum(v.total_ul for name, v in self.vessels.items() if name != "jigger")

    def pick_bottle(self, ingredient_id: str) -> None:
        """Pick a bottle to pour. Picking it again puts it down; in the pour view, a new
        bottle is brought to the same vessel."""
        self._check_open()
        if ingredient_id not in self.catalogue.ingredients:
            raise ValueError(f"unknown ingredient {ingredient_id!r}")
        if self.pouring:
            return  # both hands are on the pour
        same = ingredient_id == self.bottle and self.target is None
        self.bottle, self.tipping, self.spoon = None if same else ingredient_id, False, False

    def pick_jigger(self) -> bool:
        """Pick up the jigger to tip it into a vessel; False if it is empty."""
        self._check_open()
        if not self.vessels["jigger"].total_ul:
            return False
        self.bottle, self.tipping, self.spoon = None, True, False
        return True

    def pick_spoon(self) -> None:
        """Pick the bar spoon to stir with (picking it again puts it back)."""
        self._check_open()
        if not self.pouring:
            self.spoon, self.bottle, self.tipping = not self.spoon, None, False

    def put_down(self) -> None:
        self.bottle, self.tipping, self.spoon = None, False, False

    def aim(self, vessel: str, now_ns: int) -> None:
        """Bring the picked bottle to `vessel` (any vessel on the counter, the shaker only
        while open): the pour view."""
        self._check_open()
        if self.bottle is None:
            raise InvalidTransition("no bottle is picked")
        if not self.can_pour_into(vessel, now_ns):
            raise InvalidTransition("the shaker is closed")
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
        if not self.can_pour_into(vessel, now_ns):
            raise InvalidTransition("the shaker is closed")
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

    def close_shaker(self, now_ns: int) -> bool:
        """Ready to shake (D029): leave the pour view, then the strainer goes on the tin and
        the cap on the strainer. False unless the shaker is open and not in hand."""
        self._check_open()
        if self.mixing or not self.shaker_top.is_open(now_ns):
            return False
        self.finish_pour(now_ns)
        return self.shaker_top.close(now_ns)

    def open_shaker(self, now_ns: int) -> bool:
        """The cap comes off, then the strainer, to pour in more. False unless closed."""
        self._check_open()
        return not self.mixing and self.shaker_top.open(now_ns)

    def start_shake(self, now_ns: int, at: tuple[float, float]) -> bool:
        """Pick up the shaker at pointer point `at` to shake it; False if it is empty or not
        closed (its strainer and cap on, D029). Set down, it stays closed."""
        self._check_open()
        if not (self.vessels["shaker"].total_ul and self.shaker_top.is_closed(now_ns)):
            return False
        if not self.mixing:
            self.encounter.move_drink(DrinkState.MIXING)
            self.shake = Shake(at, now_ns)
        return True

    def shake_move(self, at: tuple[float, float], now_ns: int) -> None:
        """The pointer moved while the shaker is held."""
        if self.shake:
            self.shake.move(at, now_ns)

    def end_shake(self, now_ns: int) -> PreparationEvent | None:
        """Set the shaker down; returns the recorded shake, or None if it never shook
        (holding still is not shaking)."""
        if self.shake is None:
            return None
        shake, self.shake = self.shake, None
        metrics = shake.metrics()
        if metrics.active_ms:
            start, end = shake.start_ns // NS_PER_MS, now_ns // NS_PER_MS
            self._record(Technique.SHAKE, start, end, intensity=shake.intensity, shake=metrics)
        self._mixed()
        return self.drink.events[-1] if metrics.active_ms else None

    def start_stir(
        self, vessel: str, now_ns: int, centre: tuple[float, float], at: tuple[float, float]
    ) -> bool:
        """Put the picked spoon into `vessel` (the mixing glass or the glass) to stir it by
        circling the pointer around `centre`, from pointer point `at`; False without the
        spoon, in another vessel or an empty one."""
        self._check_open()
        if not (self.spoon and vessel in STIRRED_IN and self.vessels[vessel].total_ul):
            return False
        if not self.mixing:
            self.encounter.move_drink(DrinkState.MIXING)
            self.stir, self.stirring = Stir(centre, at, now_ns), vessel
        return True

    def stir_move(self, at: tuple[float, float], now_ns: int) -> None:
        """The pointer moved while stirring."""
        if self.stir:
            self.stir.move(at, now_ns)

    def end_stir(self, now_ns: int) -> PreparationEvent | None:
        """Let go: the spoon goes back to its holder. Returns the recorded stir, or None if
        it never went a full turn one way."""
        if self.stir is None:
            return None
        stir, self.stir, self.spoon = self.stir, None, False
        metrics = stir.metrics()
        if metrics.active_ms:
            start, end = stir.start_ns // NS_PER_MS, now_ns // NS_PER_MS
            rotations, vessel = stir.rotations, self.vessels[self.stirring].vessel_id
            self._record(
                Technique.STIR, start, end, vessel=vessel, rotations=rotations, stir=metrics
            )
        self._mixed()
        return self.drink.events[-1] if metrics.active_ms else None

    def _mixed(self) -> None:
        """Mixing stopped: ready if it was ever mixed, else back to adding ingredients."""
        self.encounter.move_drink(
            DrinkState.READY if mixed_ms(self.drink) else DrinkState.ASSEMBLING
        )

    def serve(self, now_ns: int) -> Outcome:
        """Hand over the drink in its glass; the guest reacts at once. Needs a drink."""
        self._check_open()
        if not self.drink_ul:
            raise InvalidTransition("nothing to serve")
        self.finish_pour(now_ns)
        self.end_shake(now_ns)
        self.end_stir(now_ns)
        self.shaker_top.uncap(now_ns)  # the strainer stays on to strain through (D029)
        glass = self.vessels["glass"]
        for vessel in SERVED_FROM:  # ponytail: the strained pour comes in T017
            for ingredient_id, amount in self.vessels[vessel].empty().items():
                glass.fill(ingredient_id, amount)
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
            self.end_shake(now_ns)
            self.end_stir(now_ns)
            if self.drink is None or self.drink.state is not DrinkState.ASSEMBLING:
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
        intensity=None,
        shake=None,
        rotations=None,
        stir=None,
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
                intensity=intensity,
                shake=shake,
                rotations=rotations,
                stir=stir,
            )
        )

    def _guest_says(self, line: Localized) -> None:
        self.lines.append(Line("guest", getattr(line, self.language)))
