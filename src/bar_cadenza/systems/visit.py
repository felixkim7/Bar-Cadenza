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
spoon goes back. Ice (T017, D031, systems/ice.py) comes from the ice well: a big cube
with the tongs or a scoop of small cubes or crushed ice, put into the shaker (while open),
the mixing glass or the glass; shaking or stirring with ice melts water into the drink.
Straining is its own step (D031): pick the shaker (its cap comes off, its strainer stays on)
or the mixing glass (a julep strainer goes on), then the glass, and hold to pour; the ice
stays behind. Each drink starts with no glass (D031): one is chosen at the work station and
can be changed while it holds nothing; garnishes come from there too and go on the glass.
Serving hands over the glass, and the drink is evaluated (T019, systems/evaluation.py): its
craft against the recipe as the guest asked for it, and its fit with what the guest said.
The guest reacts to the outcome. Until it is served the drink can be thrown out and made
again (T020): the counter is cleared and the next ingredient starts a new drink, judged on
its own; a picked-up jigger can be dumped alone. A drink unfinished when the guest leaves is
thrown out. Discarded drinks stay in the encounter with what they used (`Drink.consumed`).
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
    GuestTurn,
    InvalidTransition,
    Order,
    Outcome,
    Phase,
    PreparationEvent,
    Talk,
    VisitRecord,
)
from bar_cadenza.domain.session import Language
from bar_cadenza.systems.evaluation import Evaluation, evaluate, mixed_ms, targets
from bar_cadenza.systems.ice import ICE_UL, ICED, IceKind, add_ice, dilute
from bar_cadenza.systems.pouring import (
    JIGGER_UL,
    MIXING_GLASS_UL,
    TIN_UL,
    Pour,
    Strain,
    Vessel,
)
from bar_cadenza.systems.shaking import Shake, ShakerTop
from bar_cadenza.systems.stirring import Stir

NS_PER_MS = 1_000_000
REPLY_DELAY_NS = 1_500 * NS_PER_MS
LEVEL = 1  # ponytail: fixed until levels exist (T032); recipes above it stay locked
STIRRED_IN = ("mixing_glass", "glass")  # the spoon goes into these
STRAINED_FROM = ("shaker", "mixing_glass")  # strained into the glass (D031)


def script_for_shift(catalogue: Catalogue, shift: int) -> VisitScript:
    """Guests take turns by shift. With one script, that guest comes every night."""
    scripts = sorted(catalogue.visits.values(), key=lambda v: v.visit_id)
    return scripts[(shift - 1) % len(scripts)]


def encounter_id(shift: int, character_id: str) -> str:
    return f"shift{shift}-{character_id}"


@dataclass
class Line:
    speaker: str  # "you" or "guest"
    text: str


class Visit:
    """The visit's state; the bar scene draws it and forwards the player's actions. Times are
    simulation nanoseconds. A visit has one drink: after serving, the talk goes on."""

    def __init__(
        self,
        catalogue: Catalogue,
        script: VisitScript,
        shift: int,
        language: Language,
        now_ns: int = 0,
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
            adjustments=script.adjustments,
        )
        self.order.check(catalogue, self.available)
        self.recipe_id = script.recipe_id or self.available[0]
        self.lines: list[Line] = []
        self.seen = 0  # lines shown to the player so far (T021)
        self._now = now_ns  # the last update
        self.expression = "neutral"
        self.outcome: Outcome | None = None  # set when served
        self.evaluation: Evaluation | None = None  # how the served drink was judged
        self._next_line = 0  # the script's next line for the current stage
        self._reply_due: tuple[int, int] | None = None  # (time, conversation revision)
        self.shake: Shake | None = None  # the shaker is held to shake
        self.stir: Stir | None = None  # a vessel is held to stir, the spoon in it
        self.stirring: str | None = None  # which one
        self.spoon = False  # the bar spoon is picked, to stir with
        self.bottle: str | None = None  # the picked bottle (an ingredient ID)
        self.ice: IceKind | None = None  # the tongs or scoop in hand, with this ice (T017)
        self.source: str | None = None  # the vessel picked to strain from (D031)
        self.garnish: str | None = None  # in hand, to put on the glass (an ingredient ID)
        self.tipping = False  # the full jigger is picked up, to tip into a vessel
        self.target: str | None = None  # the vessel poured into: the pour view is open
        self.pour: Pour | Strain | None = None
        self._clear_counter()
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
    def busy(self) -> bool:
        """Hands busy: a pour, shake or stir held. Talking goes on; the guest's wait for a
        reply does not count it (T021)."""
        return self.pouring or self.mixing

    @property
    def unread(self) -> int:
        """The guest's lines not yet shown to the player (T021)."""
        return sum(line.speaker == "guest" for line in self.lines[self.seen :])

    @property
    def open_turn(self) -> GuestTurn | None:
        """The guest's wait for a reply, if the player has not answered yet (T021)."""
        turns = self.encounter.turns
        return turns[-1] if turns and turns[-1].answered_ns is None else None

    @property
    def drink(self) -> Drink | None:
        """The drink being made or served: None before the first ingredient and after a
        discard (the discarded drinks stay in the encounter, T020)."""
        drink = self.encounter.drinks[-1] if self.encounter.drinks else None
        return None if drink is None or drink.state is DrinkState.DISCARDED else drink

    @property
    def recipe(self) -> RecipeDefinition:
        return self.catalogue.recipes[self.recipe_id]

    @property
    def targets(self) -> dict[str, int]:
        """µl per ingredient for the chosen recipe, as the guest asked for it (T019)."""
        return targets(self.recipe, self.order)

    def can_pour_into(self, vessel: str, now_ns: int) -> bool:
        """The shaker takes a pour, a tipped jigger or ice only while it is open (D029); the
        glass once there is one (D031)."""
        if vessel == "glass":
            return self.glass_id is not None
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
        if turn := self.open_turn:  # answered: the guest's wait is over
            turn.answered_ns = now_ns
            turn.started_ns = now_ns if turn.started_ns is None else turn.started_ns
        self._reply_due = (now_ns + REPLY_DELAY_NS, revision)

    def update(self, now_ns: int, typing: bool = False, seeing: bool = True) -> None:
        """Advance to `now_ns`: the pour, the guest's wait for a reply while the player's
        chat field holds a draft (`typing`) or not, the guest's reply when due, and the lines
        read while the newest is on screen (`seeing`; T021)."""
        if self.pour:
            self.pour.update(now_ns)
        self._wait(now_ns, typing)
        due = self._reply_due
        if due is not None and now_ns >= due[0]:
            self._reply_due = None
            if self.encounter.receive_reply(due[1]):  # else stale: the guest has left
                lines = self.script.after_serving if self.served else self.script.before_serving
                if self._next_line < len(lines):
                    self._guest_says(lines[self._next_line])
                    self._next_line += 1
                elif not self.served:
                    self._guest_says(self.script.waiting)
                else:
                    self.leave()
        if seeing:
            self._see(now_ns)

    def _wait(self, now_ns: int, typing: bool) -> None:
        """The guest waiting for a reply (T021, B020): time with the player's hands busy or
        a draft in the chat field is not silence; once the silence reaches the reply grace,
        the guest says the script's `nudge`, once."""
        dt, self._now = max(now_ns - self._now, 0), now_ns
        turn = self.open_turn
        if turn is None or self.gone:
            return
        if typing and turn.started_ns is None:
            turn.started_ns = now_ns
        if self.busy:
            turn.busy_ns += dt
        elif not typing:
            turn.silent_ns += dt
        grace = self.catalogue.balance.reply_grace_ms * NS_PER_MS
        if not turn.nudged and turn.silent_ns >= grace:
            turn.nudged = True
            self._guest_says(self.script.nudge)

    def _see(self, now_ns: int) -> None:
        """The newest line is on screen: every line is read, the guest's reply too."""
        self.seen = len(self.lines)
        if (turn := self.open_turn) and turn.read_ns is None:
            turn.read_ns = now_ns
        if self.encounter.talk is Talk.RESPONSE_AVAILABLE:
            self.encounter.read_reply()

    def leave(self) -> VisitRecord:
        """The guest says goodbye and goes; the visit is over. Closing the bar ends it this way too."""
        if not self.gone:
            self._guest_says(self.script.farewell, wait=False)
            self.shake = self.stir = self.pour = self.target = None  # nobody waits
            self.put_down()
            if self.drink and not self.served:  # left unfinished: thrown out (T020)
                self.drink.glass_id = self.glass_id
                self.encounter.move_drink(DrinkState.DISCARDED)
            self.encounter.move(Phase.DEPARTING)
            self.encounter.move(Phase.CLOSED)
        return self.record

    # --- the drink ---
    def choose_recipe(self, recipe_id: str) -> None:
        """Pin an unlocked recipe to the card (T018); only before the first ingredient goes
        in."""
        if self.drink is not None:
            raise InvalidTransition("the drink is already started")
        if recipe_id not in self.available:
            raise ValueError(f"recipe {recipe_id!r} is locked or unknown")
        self.recipe_id = recipe_id

    def choose_glass(self, glass_id: str) -> None:
        """Put a glass from the work station on the counter (D031), whatever the recipe
        says; one already there goes back, if it holds nothing. Whatever was in hand is put
        down."""
        self._check_open()
        glass = self.catalogue.glasses.get(glass_id)
        if glass is None:
            raise ValueError(f"unknown glass {glass_id!r}")
        held = self.vessels["glass"]
        if held.total_ul or held.ice or (self.drink and self.drink.garnishes):
            raise InvalidTransition("the glass holds the drink")
        if self.pouring or self.mixing or self.target == "glass":
            raise InvalidTransition("the glass is in use")
        self.put_down()
        self.glass_id = glass_id
        self.vessels["glass"] = Vessel(glass_id, glass.capacity_ul)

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
            spilled += self.pour.spills.items()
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
        self.put_down()
        self.bottle = None if same else ingredient_id

    def pick_jigger(self) -> bool:
        """Pick up the jigger to tip it into a vessel; False if it is empty."""
        self._check_open()
        if not self.vessels["jigger"].total_ul:
            return False
        self.put_down()
        self.tipping = True
        return True

    def pick_spoon(self) -> None:
        """Pick the bar spoon to stir with (picking it again puts it back)."""
        self._check_open()
        if not self.pouring:
            spoon = not self.spoon
            self.put_down()
            self.spoon = spoon

    def put_down(self) -> None:
        self.bottle = self.ice = self.source = self.garnish = None
        self.tipping = self.spoon = False

    def pick_ice(self, kind: IceKind) -> None:
        """Take the tongs with a big cube, or the scoop with small cubes or crushed ice, for
        one vessel (T017)."""
        self._check_open()
        if kind not in ICE_UL:
            raise ValueError(f"unknown ice {kind!r}")
        if not self.pouring:
            self.put_down()
            self.ice = kind

    def add_ice(self, vessel: str, now_ns: int) -> bool:
        """Put the ice in hand into `vessel` (the shaker only while open), then the tool goes
        back; False if there is no room for it (still in hand). Recorded as it goes in."""
        self._check_open()
        if self.ice is None or vessel not in ICED:
            raise InvalidTransition("no ice in hand, or not where ice goes")
        if not self.can_pour_into(vessel, now_ns):
            raise InvalidTransition("the shaker is closed, or there is no glass")
        into = self.vessels[vessel]
        if not add_ice(into, self.ice):
            return False
        self._assemble(now_ns)
        ms = now_ns // NS_PER_MS
        self._record(
            Technique.ADD_ICE, ms, ms, amount=ICE_UL[self.ice], vessel=into.vessel_id, ice=self.ice
        )
        self.ice = None
        return True

    def pick_garnish(self, garnish_id: str) -> None:
        """Take a garnish from its container at the work station, for the glass (D031)."""
        self._check_open()
        found = self.catalogue.ingredients.get(garnish_id)
        if found is None or found.category != "garnish":
            raise ValueError(f"unknown garnish {garnish_id!r}")
        if not self.pouring:
            self.put_down()
            self.garnish = garnish_id

    def add_garnish(self, vessel: str, now_ns: int) -> bool:
        """Put the garnish in hand on the glass, recorded as it goes on; False if that
        garnish is on it already (still in hand)."""
        self._check_open()
        if self.garnish is None or vessel != "glass" or self.glass_id is None:
            raise InvalidTransition("no garnish in hand, or no glass for it")
        if self.drink and self.garnish in self.drink.garnishes:
            return False
        if self.drink is None:  # a garnish first: the drink is started
            self._assemble(now_ns)
        ms = now_ns // NS_PER_MS
        self._record(Technique.GARNISH, ms, ms, self.garnish, vessel=self.glass_id)
        self.garnish = None
        return True

    def can_strain(self, vessel: str) -> bool:
        """`vessel` holds a drink to strain, and is not being shaken or stirred."""
        return vessel in STRAINED_FROM and bool(self.vessels[vessel].total_ul) and not self.mixing

    def pick_source(self, vessel: str, now_ns: int) -> None:
        """Pick the shaker or the mixing glass to strain into the glass (D031): the shaker's
        cap comes off (or its strainer goes on); the mixing glass takes a julep strainer.
        Picking it again puts it down."""
        self._check_open()
        if not self.can_strain(vessel):
            raise InvalidTransition("nothing to strain")
        if self.pouring:
            return
        same = vessel == self.source
        self.put_down()
        if not same:
            self.source = vessel
            if vessel == "shaker":
                self.shaker_top.strain(now_ns)

    def aim(self, vessel: str, now_ns: int) -> None:
        """Bring the picked bottle to `vessel` (any vessel on the counter, the shaker only
        while open), or the vessel picked to strain to the glass: the pour view."""
        self._check_open()
        if self.source is not None:
            if vessel != "glass" or self.glass_id is None:
                raise InvalidTransition("strain into the glass")
        elif self.bottle is None:
            raise InvalidTransition("no bottle is picked")
        elif not self.can_pour_into(vessel, now_ns):
            raise InvalidTransition("the shaker is closed, or there is no glass")
        self.target = vessel

    def start_pour(self, now_ns: int) -> bool:
        """Tilt the bottle over the target and pour; False outside the pour view."""
        self._check_open()
        if (self.bottle is None and self.source is None) or self.target is None:
            return False
        if self.source and not self.shaker_ready(now_ns):
            return False  # the shaker's cap is still coming off
        if not self.pouring:
            into = self.vessels[self.target]
            if self.source:  # the drink stays as mixed
                self.pour = Strain(self.vessels[self.source], into, now_ns)
            else:
                self._assemble(now_ns)
                self.pour = Pour(self.bottle, into, now_ns)
        return True

    def shaker_ready(self, now_ns: int) -> bool:
        """The shaker can be strained from: its strainer on, its cap off."""
        top = self.shaker_top
        return self.source != "shaker" or (
            top.strainer.on and not top.cap.on and not top.moving(now_ns)
        )

    def end_pour(self, now_ns: int) -> int:
        """Set the bottle upright and record what landed; returns the µl spilled."""
        if not self.pouring:
            return 0
        pour, self.pour = self.pour, None
        pour.update(now_ns)
        start, end = pour.start_ns // NS_PER_MS, now_ns // NS_PER_MS
        if isinstance(pour, Strain):  # each ingredient (and water) that left, as it landed
            for iid, out in pour.out.items():
                spilled = pour.spills.get(iid, 0)
                into, source = pour.vessel.vessel_id, pour.source.vessel_id
                self._record(
                    Technique.STRAIN, start, end, iid, out - spilled, spilled, into, source=source
                )
        elif pour.poured_ul:
            self._record(
                Technique.MEASURE,
                start,
                end,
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
            self.bottle = self.source = None
        return was_open

    def tip(self, vessel: str, now_ns: int) -> int:
        """Tip the picked-up jigger into `vessel`, all at once; returns the µl that went in.
        The pour view opens on that vessel, so the next bottle can be poured straight in."""
        self._check_open()
        if not self.tipping or vessel == "jigger":
            raise InvalidTransition("the jigger is not picked up")
        if not self.can_pour_into(vessel, now_ns):
            raise InvalidTransition("the shaker is closed, or there is no glass")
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
        the cap on the strainer (only the cap once strained from). False unless the cap is
        off, nothing moves and it is not in hand."""
        self._check_open()
        top = self.shaker_top
        if self.mixing or top.moving(now_ns) or top.cap.on:
            return False
        self.finish_pour(now_ns)
        if self.source == "shaker":
            self.source = None
        return top.close(now_ns)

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
            water = dilute(self.vessels["shaker"], True, metrics.active_ms, shake.intensity)
            self._record(
                Technique.SHAKE,
                start,
                end,
                intensity=shake.intensity,
                shake=metrics,
                dilution=water,
            )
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
            stirred = self.vessels[self.stirring]
            water = dilute(stirred, False, metrics.active_ms)
            self._record(
                Technique.STIR,
                start,
                end,
                vessel=stirred.vessel_id,
                rotations=stir.rotations,
                stir=metrics,
                dilution=water,
            )
        self._mixed()
        return self.drink.events[-1] if metrics.active_ms else None

    def _mixed(self) -> None:
        """Mixing stopped: ready if it was ever mixed, else back to adding ingredients."""
        self.encounter.move_drink(
            DrinkState.READY if mixed_ms(self.drink) else DrinkState.ASSEMBLING
        )

    def serve(self, now_ns: int) -> Outcome:
        """Hand over the glass (D031); the guest reacts as it reaches them. Needs something
        in the glass: a shaken or stirred drink is strained into it first."""
        self._check_open()
        if not self.vessels["glass"].total_ul:
            raise InvalidTransition("nothing in the glass")
        self.finish_pour(now_ns)
        self.end_shake(now_ns)
        self.end_stir(now_ns)
        self.put_down()
        if self.drink.state is not DrinkState.READY:
            self.encounter.move_drink(DrinkState.READY)
        self._record(Technique.SERVE, now_ns // NS_PER_MS, now_ns // NS_PER_MS)
        self.drink.glass_id = self.glass_id
        drink = self.encounter.move_drink(DrinkState.SERVED)
        self.evaluation = evaluate(self.catalogue, self.recipe, drink, self.order)
        self.outcome = self.evaluation.outcome
        self.expression = "pleased" if self.outcome is Outcome.PLEASED else "disappointed"
        self._guest_says(getattr(self.script.reactions, self.outcome.value), now_ns)
        self._next_line = 0
        self.encounter.move(Phase.VISITING)
        return self.outcome

    def discard(self, now_ns: int) -> bool:
        """Throw the drink out to start again (T020); False if there is none. What is in
        progress is finished and recorded on it (it used what it used); then every vessel is
        emptied, ice and garnish too, the shaker stands open, the glass goes back and the
        guest remarks on it. The order stays; the next ingredient starts a new drink, and a
        recipe can be pinned again."""
        self._check_open()
        if self.drink is None:
            return False
        self.finish_pour(now_ns)
        self.end_shake(now_ns)
        self.end_stir(now_ns)
        self.put_down()
        self.drink.glass_id = self.glass_id
        self.encounter.move_drink(DrinkState.DISCARDED)
        self._clear_counter()
        self._guest_says(self.script.discarded, now_ns)
        return True

    def dump_jigger(self) -> int:
        """Pour the picked-up jigger away (T020); returns the µl thrown out. The drink is
        untouched: what is in the jigger is not in it (it was used when measured)."""
        self._check_open()
        if not self.tipping:
            raise InvalidTransition("the jigger is not picked up")
        self.tipping = False
        return sum(self.vessels["jigger"].empty().values())

    # --- helpers ---
    def _clear_counter(self) -> None:
        """Empty vessels, the shaker open with its strainer and cap beside it, no glass."""
        self.source = None
        self.glass_id: str | None = None  # the glass chosen for the drink (D031)
        self.vessels = {
            "jigger": Vessel("jigger", JIGGER_UL),
            "shaker": Vessel("shaker", TIN_UL),
            "mixing_glass": Vessel("mixing_glass", MIXING_GLASS_UL),
            "glass": Vessel("glass", 0),  # no glass yet: nothing goes in
        }
        self.shaker_top = ShakerTop()  # open: the strainer and cap beside the tin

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
        ice=None,
        source=None,
        dilution=None,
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
                ice=ice,
                source_id=source,
                dilution_ul=dilution,
            )
        )

    def _guest_says(self, line: Localized, now_ns: int | None = None, wait=True) -> None:
        """The guest's line; unless they are leaving (`wait` False), they wait for a reply
        from it, if not waiting already (T021)."""
        self.lines.append(Line("guest", getattr(line, self.language)))
        if wait and self.open_turn is None:
            self.encounter.turns.append(GuestTurn(self._now if now_ns is None else now_ns))
