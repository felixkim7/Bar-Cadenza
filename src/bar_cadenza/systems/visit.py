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
Served, the guest drinks it over the script's `drink_ms`, a sip at a time (T022, B021), and
leaves only once it is finished: at a pause in the talk, as the reply once the lines after
serving have run out, or a few exchanges later; the glass is cleared away. Nudges and
discard remarks are capped per visit, and nothing happens once the guest has gone.

Questions and nudges (T033C, D057): after the guest's reply to the player, a quiet spell of
`question_after_ms` brings a question of their own for the bartender, by the relationship
stage, at most their `curiosity` a visit; a line left unanswered for the reply grace brings
the script's nudge, once a visit. Below level 8 only time with free hands counts; from
level 8 busy hands do not matter, so they come during a pour, shake or stir too.

Muddling, blending and cocktail picks (T017C, D033): a garnish in hand can be dropped into
the shaker (while open), the mixing glass, the blender or the glass, and stays in hand for
the next piece; with the muddler picked, holding a vessel with pieces in it and moving the
pointer down and up presses them (systems/muddling.py). The blender's jar is a vessel like
the shaker; holding its switch blends, its ice turning to slush over the hold, and it is
poured into the glass like a strained drink, its unblended ice left behind. A cocktail pick
in hand skewers garnishes (up to ON_A_PICK) and goes into the glass with them; each is
recorded as a garnish on that pick. A rim's coating goes only on the glass's rim.

Replies from the AI service (T025, D036): with live dialogue on, the bar sends the player's
message to the backend instead of waiting for the script, and the validated reply comes back
through `answer`: the guest's line, expression and revealed facts; a recipe the guest settles
on changes a named order (D055) but is never pinned to the card (D057); and they leave only
once the drink is finished (B021); a reply that fails is answered by the script's next
line. With `ai_lines` on (T033C, D057), the lines nobody asked for, a question, a nudge,
the reaction to the drink and a discard remark, wait as `cue` for the bar to have the AI
write them (`cue_said`); the written line stands in if the AI fails or takes CUE_WAIT_NS,
or is said at once (a reaction or discard remark) when the player speaks first. The greeting
and the farewell come from the AI too (T033C round 5): a returning guest arrives once the
bar has their greeting (`arrive`), which orders a drink offered or asks for a
recommendation; at a pause or after the last exchanges the farewell waits for the AI
(`_go`), and a reply that proposes leaving is the goodbye itself. Closing the bar keeps the
written farewell.

Returning guests (T028): a guest met before plays their next script (`script_for`),
greets by how the last visit went and, if its drink pleased them, orders it again by name.
What they told before counts as told (`known`), so it is not told again.

Stock (T031, D047, systems/economy.py): given the bar's stock, kept per inventory item (each
bottle on its own, D048), a bottle or garnish with none left cannot be picked (OutOfStock), a
pour stops when the bottle runs dry, and `used` and `wasted` say what the visit took from
each item and what of that never reached the guest. The card starts empty: the player pins
a recipe from the book, at any time before serving, and serving needs one (D057).

Levels (T032, systems/progression.py): given the player's progress, only the recipes the
level has opened are offered, an item it has not opened cannot be picked (Locked) and its
stock does not count, and a named order it has not opened is asked as a recommendation.
"""

from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass

from bar_cadenza.ai.dialogue import DialogueReply
from bar_cadenza.domain.catalogue import (
    MAX_ASKED,
    Adjustment,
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
    Line,
    Order,
    Outcome,
    Phase,
    PreparationEvent,
    Talk,
    VisitRecord,
)
from bar_cadenza.domain.session import Language
from bar_cadenza.systems import progression
from bar_cadenza.systems.economy import ingredient, pour_from, short
from bar_cadenza.systems.evaluation import Evaluation, evaluate, mixed_ms, targets
from bar_cadenza.systems.ice import ICE_UL, ICED, IceKind, add_ice, dilute
from bar_cadenza.systems.muddling import Muddle
from bar_cadenza.systems.pouring import (
    BLENDER_UL,
    JIGGER_UL,
    MIXING_GLASS_UL,
    TIN_UL,
    Pour,
    Strain,
    Vessel,
)
from bar_cadenza.systems.progression import Progress
from bar_cadenza.systems.rapport import silence
from bar_cadenza.systems.requests import problems
from bar_cadenza.systems.shaking import Shake, ShakerTop
from bar_cadenza.systems.stirring import Stir

NS_PER_MS = 1_000_000
REPLY_DELAY_NS = 1_500 * NS_PER_MS
STIRRED_IN = ("mixing_glass", "glass")  # the spoon goes into these
STRAINED_FROM = ("shaker", "mixing_glass", "blender")  # poured into the glass (D031, T017C)
MUDDLED_IN = ("shaker", "mixing_glass", "glass")  # the muddler goes into these (T017C)
DROPPED_IN = ("shaker", "mixing_glass", "blender", "glass")  # garnish pieces go into these
RIMS = ("tajin_rim", "sugar_rim", "salt_rim")  # coatings: only on the glass's rim (T017C)
PICKS = ("ball", "ring")  # the cocktail picks (T017C)
ON_A_PICK = 3  # garnishes skewered on one pick, at most
GARNISH_PIECES = 3  # pieces of one garnish on a glass, at most (D054: an extra lime wedge)
SIPS = 8  # the served glass empties a sip at a time (T022)
# The guest looks to be speaking a line for this long, by its length (T033).
# ponytail: one rate for ko and en; tune by language after playtests if it reads wrong.
SPEAK_NS_PER_CHAR = 60 * NS_PER_MS
SPEAK_NS = (1_200 * NS_PER_MS, 5_000 * NS_PER_MS)  # at least, at most
# How long a line the game calls for waits for the AI before the written one stands in (T033C).
# ponytail: one game-time wait for every cue; tune per cue after live playtests if it reads wrong.
CUE_WAIT_NS = 10_000 * NS_PER_MS


@dataclass(frozen=True)
class Cue:
    """A line nobody asked for that the guest is about to say (T033C): `kind` as the dialogue
    contract's cue, the written `line` standing in (None: nothing is said if the AI fails; a
    question when the guest's written ones are all asked), its `mood` (None: the AI's
    expression), and since when it waits."""

    kind: str
    line: Localized | None
    mood: str | None
    since_ns: int


class OutOfStock(InvalidTransition):
    """None of this inventory item is left in stock (T031): a bottle, or a garnish (D048)."""

    def __init__(self, item: str) -> None:
        super().__init__(f"out of {item}")
        self.item = item


class Locked(InvalidTransition):
    """An inventory item or a tool the player's level has not opened yet (T032)."""

    def __init__(self, item: str, level: int) -> None:
        super().__init__(f"{item} opens at level {level}")
        self.item, self.level = item, level


def guests_for_shift(catalogue: Catalogue, shift: int) -> list[str]:
    """The night's guests in their order of arrival (T033, D053): the balance's
    `guests_per_shift` of the written guests, at most all of them, taking turns night after
    night in `guest_order` (then any other by the ID of their first visit); with as many
    seats as guests, every guest comes every night in that order."""
    order = catalogue.balance.guest_order if catalogue.balance else ()
    firsts = sorted(
        (v for v in catalogue.visits.values() if v.visit == 1),
        key=lambda v: (order.index(v.character_id) if v.character_id in order else len(order),
                       v.visit_id),
    )  # fmt: skip
    seats = min(catalogue.balance.guests_per_shift if catalogue.balance else 1, len(firsts))
    return [firsts[((shift - 1) * seats + i) % len(firsts)].character_id for i in range(seats)]


def next_guest(catalogue: Catalogue, shift: int, visited: Collection[str]) -> str | None:
    """The night's next guest not yet seen to (`visited`: encounter IDs), or None once the
    night has had them all (T033)."""
    guests = guests_for_shift(catalogue, shift)
    return next((g for g in guests if encounter_id(shift, g) not in visited), None)


def script_for(
    catalogue: Catalogue,
    guest: str,
    shift: int,
    visits: Sequence[VisitRecord] = (),
    bands: Mapping[str, str] | None = None,
) -> VisitScript:
    """The guest's script for `shift`: met before in `visits` (the save's), their next
    script (T028), of those whose relationship stage the guest has reached (T032: their bond
    from those visits, each one's conversation band from `bands` by encounter ID, neutral if
    not there); of a visit's scripts, the one for the highest stage reached. A return whose
    story they have told (every fact its lines tell is known from earlier visits) is not
    played again (T033C, D057): once none is left, their everyday returns (those that tell
    nothing) for the highest stage reached take turns by the visit's number (the earliest on
    its own number); a guest with none plays the last one again, as before."""
    before = [v for v in visits if v.shift < shift]
    met = sum(v.character_id == guest for v in before)
    p = catalogue.progression
    points = progression.bond(p, before, bands or {}, guest) if p else 0
    own = [
        v
        for v in catalogue.visits.values()
        if v.character_id == guest
        and v.visit <= met + 1
        and progression.needs(p, v.stage) <= points
    ]

    def rank(v: VisitScript) -> tuple[int, int]:
        return v.visit, progression.needs(p, v.stage)

    def tells(v: VisitScript) -> set[str]:
        return {f for line in (*v.before_serving, *v.after_serving) for f in line.reveals}

    known = {f for v in before if v.character_id == guest for f in v.facts}
    stories = [v for v in own if v.visit > 1 and tells(v) - known]
    if met == 0 or stories:
        return max(stories or own, key=rank)
    everyday = [v for v in own if v.visit > 1 and not tells(v)]
    if not everyday:
        return max(own, key=rank)
    top = max(progression.needs(p, v.stage) for v in everyday)
    turns = sorted((v for v in everyday if progression.needs(p, v.stage) == top), key=rank)
    return turns[(met + 1 - turns[0].visit) % len(turns)]


def script_for_shift(
    catalogue: Catalogue,
    shift: int,
    visits: Sequence[VisitRecord] = (),
    bands: Mapping[str, str] | None = None,
    seat: int = 0,
) -> VisitScript:
    """The script of the night's guest in `seat` (0: the first to arrive; `script_for`)."""
    guest = guests_for_shift(catalogue, shift)[seat]
    return script_for(catalogue, guest, shift, visits, bands)


def encounter_id(shift: int, character_id: str) -> str:
    return f"shift{shift}-{character_id}"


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
        earlier: Sequence[VisitRecord] = (),
        stock: Mapping[str, int] | None = None,
        progress: Progress | None = None,
        stage: str | None = None,
        arriving: bool = False,
    ) -> None:
        """`earlier`: this guest's finished visits in the save, oldest first (T028); `stock`:
        the bar's at the start (µl, or garnish pieces, per ingredient; T031), None for no
        limits; `progress`: what is open at the player's level (T032), None for everything.
        A named order the level has not opened yet is asked as a recommendation. `stage`: the
        player's relationship stage with the guest (T032), told to the live dialogue. With
        `arriving` the guest has not come in yet: they do once the bar calls `arrive`, with
        the AI's greeting or the written one (T033C)."""
        self.catalogue, self.script, self.shift, self.language = catalogue, script, shift, language
        self.stock = None if stock is None else dict(stock)
        self.guest = catalogue.characters[script.character_id]
        self.encounter = Encounter(encounter_id(shift, self.guest.character_id))
        self.set_progress(progress)
        last = earlier[-1] if earlier else None
        self.last_recipe_id = last.recipe_id if last else None  # for an AI greeting (T033C)
        pleased = last is not None and last.outcome is Outcome.PLEASED
        again = last.recipe_id if pleased and last.recipe_id in self.available else None
        recipe_id = again if script.greeting and again else script.recipe_id
        if recipe_id in catalogue.recipes and recipe_id not in self.available:
            recipe_id = None
        self._order(recipe_id, script.adjustments if recipe_id == script.recipe_id else ())
        # a return greets by how the last visit went (T028)
        greeting = script.greeting
        written = (greeting.pleased if pleased else greeting.otherwise) if greeting else None
        self._greeting = written or self.guest.opening
        self.arrived = False  # the guest has come in and ordered (T033C)
        # the recipe on the card: pinned by the player only, never on its own (D056, D057)
        self.recipe_id: str | None = None
        self.lines: list[Line] = []
        # what the guest told in earlier visits (T028): known, never told again
        self.known = tuple(dict.fromkeys(f for v in earlier for f in v.facts))
        # the questions they asked the bartender before (T033C): never asked again
        self.asked_before = tuple(
            dict.fromkeys(
                line.text
                for v in earlier
                for line in v.lines
                if line.speaker == "guest" and ("?" in line.text or "？" in line.text)
            )
        )
        self.meeting = len(earlier) + 1  # how many times the guest has come, this time too
        self.stage = stage
        self.facts: list[str] = []  # the guest's fact IDs told so far in this visit (T023)
        self.fact_lines: dict[str, int] = {}  # each told fact's line, its evidence (T027)
        self.busy_lines: list[int] = []  # the player's, said while making the drink (T029)
        self.mode = "offline"  # who answered: "live" or "mock" once an AI reply is applied
        self.seen = 0  # lines shown to the player so far (T021)
        self._now = now_ns  # the last update
        self._active_ns = now_ns  # the talk's last line or keystroke, for a pause (T022)
        self._after = 0  # the player's messages since the drink was finished (T022)
        self._unprompted = 0  # discard remarks said (T022)
        self._nudges = self._questions = 0  # said this visit (T033C)
        self._said: Counter[str] = Counter()  # each repeated line's uses (`_variant`, T033C)
        self.ai_lines = False  # the AI writes the lines nobody asked for (T033C): the bar's
        self.cue: Cue | None = None  # such a line waiting for the AI's words
        self.expression = "neutral"  # the mood of the guest's newest line
        self._spoke = (now_ns, 0)  # when the newest line was said, and its length (`face`)
        self.left_ns: int | None = None  # when the guest went (T033C: a wait's last moment)
        self.outcome: Outcome | None = None  # set when served
        self.served_ns: int | None = None  # when it was handed over (T022)
        self.evaluation: Evaluation | None = None  # how the served drink was judged
        self._next_line = 0  # the script's next line for the current stage
        self._reply_due: tuple[int, int] | None = None  # (time, conversation revision)
        self.shake: Shake | None = None  # the shaker is held to shake
        self.stir: Stir | None = None  # a vessel is held to stir, the spoon in it
        self.stirring: str | None = None  # which one
        self.spoon = False  # the bar spoon is picked, to stir with
        self.muddler = False  # the muddler is picked, to muddle with (T017C)
        self.muddle: Muddle | None = None  # the pieces in a vessel being pressed
        self.muddling: str | None = None  # which one
        self.blend_ns: int | None = None  # the blender's switch held since (T017C)
        self._blended_ms = self._blend_water = 0  # this hold's blending so far, and its slush
        self.pick: str | None = None  # a cocktail pick in hand (T017C)
        self.skewered: list[str] = []  # the garnishes on it
        self.bottle: str | None = None  # the picked bottle (an ingredient ID)
        self.item: str | None = None  # which bottle that is: its inventory item (D048)
        self.ice: IceKind | None = None  # the tongs or scoop in hand, with this ice (T017)
        self.source: str | None = None  # the vessel picked to strain from (D031)
        self.garnish: str | None = None  # in hand, to put on the glass (an ingredient ID)
        self.tipping = False  # the full jigger is picked up, to tip into a vessel
        self.target: str | None = None  # the vessel poured into: the pour view is open
        self.pour: Pour | Strain | None = None
        self._in_glass: dict[str, int] = {}  # what the served glass held (T031)
        self._clear_counter()
        if not arriving:
            self.arrive(None, now_ns)

    def _order(self, recipe_id: str | None, adjustments: tuple[Adjustment, ...] = ()) -> None:
        """The guest's order: `recipe_id` named, or None for a recommendation."""
        eid = self.encounter.encounter_id
        self.order = Order(
            order_id=f"{eid}-o1",
            encounter_id=eid,
            kind="recommendation" if recipe_id is None else "named",
            recipe_id=recipe_id,
            revealed=self.script.revealed,
            adjustments=adjustments,
        )
        # what the guest asks as they talk is for the drink their script names (T033B)
        self._asks = self.order.kind == "named" and recipe_id == self.script.recipe_id
        self.order.check(self.catalogue, self.available)

    def arrive(self, greeting: DialogueReply | None, now_ns: int) -> None:
        """The guest comes in, sits down and orders. With the AI's `greeting` (T033C, already
        checked: a drink it names is one offered) its line, and its order: that drink, or a
        recommendation when it names none; the script's lines still ask only about the
        script's drink. Else the written greeting and the order the script and the last visit
        decide. Once only."""
        if self.arrived:
            return
        self.arrived, self._now, self._active_ns = True, now_ns, now_ns
        if greeting is None:
            self._guest_says(self._greeting, now_ns)
        else:
            proposal = greeting.order_proposal
            named = (
                proposal.recipe_id if proposal and proposal.recipe_id in self.available else None
            )
            self._order(named)
            mood = greeting.expression_id
            self._speak(greeting.utterance, greeting.new_revelations, now_ns, mood=mood)
        self.encounter.read_reply()  # the guest's line is on screen; the player's turn
        self.encounter.move(Phase.ORDERING)

    def set_progress(self, progress: Progress | None) -> None:
        """What is open at the player's level (T032): the recipes offered, the items that can
        be picked. The level cheat changes it mid-visit; the order stays as it was made."""
        self.progress = progress
        self.available = [
            r for r in self.catalogue.recipes if progress is None or progress.recipe(r)
        ]

    # --- state the scene reads ---
    @property
    def gone(self) -> bool:
        return self.encounter.closed

    @property
    def served(self) -> bool:
        return self.outcome is not None

    def drink_left(self, now_ns: int) -> float:
        """The share of the served drink still in the glass, falling a sip at a time over
        the script's `drink_ms` (T022); 1 until served."""
        if self.served_ns is None:
            return 1.0
        sips = (now_ns - self.served_ns) * SIPS // (self.script.drink_ms * NS_PER_MS)
        return 1 - min(max(sips, 0), SIPS) / SIPS

    def finished(self, now_ns: int) -> bool:
        """The served drink is all drunk: the guest may leave (T022)."""
        return self.drink_left(now_ns) == 0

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
        last = turns[-1] if turns else None
        return last if last and last.answered_ns is None and last.ended_ns is None else None

    @property
    def drink(self) -> Drink | None:
        """The drink being made or served: None before the first ingredient and after a
        discard (the discarded drinks stay in the encounter, T020)."""
        drink = self.encounter.drinks[-1] if self.encounter.drinks else None
        return None if drink is None or drink.state is DrinkState.DISCARDED else drink

    @property
    def recipe(self) -> RecipeDefinition | None:
        """The recipe pinned to the card, if any."""
        return self.catalogue.recipes[self.recipe_id] if self.recipe_id else None

    @property
    def targets(self) -> dict[str, int]:
        """µl per ingredient for the chosen recipe: the house recipe's, never what the guest
        asked for (D054: the player has to catch it in the conversation)."""
        return targets(self.recipe) if self.recipe else {}

    def can_pour_into(self, vessel: str, now_ns: int) -> bool:
        """The shaker takes a pour, a tipped jigger or ice only while it is open (D029); the
        glass once there is one (D031)."""
        if vessel == "glass":
            return self.glass_id is not None
        return vessel != "shaker" or self.shaker_top.is_open(now_ns)

    @property
    def mixing(self) -> bool:
        """A shake, stir, muddling or blend in progress: hands busy."""
        busy = (self.shake, self.stir, self.muddle, self.blend_ns)
        return any(x is not None for x in busy)

    def mixed_ms(self, now_ns: int, technique: Technique | None = None) -> int:
        """Shaking, stirring and blending so far, the one in progress included."""
        running = 0
        if self.shake and technique in (None, Technique.SHAKE):
            running = self.shake.active_ms
        elif self.stir and technique in (None, Technique.STIR):
            running = self.stir.active_ms
        elif self.blend_ns is not None and technique in (None, Technique.BLEND):
            running = max(now_ns - self.blend_ns, 0) // NS_PER_MS
        return mixed_ms(self.drink, technique) + running

    # --- stock (T031) ---
    @property
    def used(self) -> dict[str, int]:
        """What the visit has taken from stock so far, in µl or garnish pieces: every drink's
        pours with their spills and its garnishes (Drink.consumed), the pour under way too."""
        total: Counter[str] = Counter()
        for drink in self.encounter.drinks:
            consumed = drink.consumed
            total.update(consumed.ingredients)
            total.update(consumed.garnishes)
        if isinstance(self.pour, Pour):
            total[self.pour.item_id or self.pour.ingredient_id] += self.pour.poured_ul
        return {item: n for item, n in total.items() if n}

    @property
    def wasted(self) -> dict[str, int]:
        """Of `used`, what never reached the guest: the drinks thrown out, and of the one
        served, what spilled, was dumped or stayed behind in a vessel; an ingredient poured
        from two bottles in the share each gave."""
        total: Counter[str] = Counter()
        for drink in self.encounter.drinks:
            consumed = drink.consumed
            if drink.state is DrinkState.DISCARDED:
                total.update(consumed.ingredients)
                total.update(consumed.garnishes)
            elif drink.state is DrinkState.SERVED:
                poured: Counter[str] = Counter()
                for item, ul in consumed.ingredients.items():
                    poured[ingredient(self.catalogue, item)] += ul
                for item, ul in consumed.ingredients.items():
                    iid = ingredient(self.catalogue, item)
                    total[item] += max(ul - self._in_glass.get(iid, 0) * ul // poured[iid], 0)
        return {item: n for item, n in total.items() if n}

    @property
    def served_from(self) -> dict[str, int]:
        """What left each bottle for the drink served (µl per item), which sets its price
        (D048); empty until served."""
        served = [d for d in self.encounter.drinks if d.state is DrinkState.SERVED]
        return dict(served[0].consumed.ingredients) if served else {}

    def left(self, item: str) -> int | None:
        """What is left in stock of an inventory item (µl, or garnish pieces): the visit's
        use and the pieces on the pick in hand taken off. None without stock limits."""
        return None if self.stock is None else self._lefts()(item)

    def _lefts(self) -> Callable[[str], int]:
        """What is left of each item; nothing of one the level has not opened (T032)."""
        used = Counter(self.used)
        used.update(self.skewered)
        is_open = self.progress.item if self.progress is not None else lambda item: True
        return lambda item: self.stock.get(item, 0) - used[item] if is_open(item) else 0

    @property
    def makeable(self) -> list[str]:
        """The unlocked recipes there is enough left to make as written."""
        if self.stock is None:
            return list(self.available)
        left = self._lefts()
        recipes = self.catalogue.recipes
        return [r for r in self.available if not short(self.catalogue, recipes[r], left)]

    def check_tool(self, tool: str) -> None:
        """Locked if the level has not opened the tool (T032): the mixing glass, the bar
        spoon, crushed ice, the muddler, the blender, the picks."""
        if self.progress is not None and not self.progress.tool(tool):
            raise Locked(tool, self.progress.unlocks.tools[tool])

    def _in_stock(self, item: str) -> None:
        """Locked if the level has not opened it (T032), OutOfStock if none is left."""
        if self.progress is not None and not self.progress.item(item):
            raise Locked(item, self.progress.unlocks.items[item])
        if (n := self.left(item)) is not None and n <= 0:
            raise OutOfStock(item)

    @property
    def record(self) -> VisitRecord:
        return VisitRecord(
            self.encounter.encounter_id,
            self.shift,
            self.guest.character_id,
            self.recipe_id if self.served else None,
            self.outcome or Outcome.NOT_SERVED,
            tuple(self.lines),
            tuple(self.facts),
            self.order.revealed,
            self.mode,
            tuple(self.fact_lines.items()),
        )

    # --- conversation ---
    def say(self, text: str, now_ns: int, scripted: bool = True) -> int:
        """The player's message; returns its revision. The script's reply comes after
        REPLY_DELAY_NS of game time; with `scripted` False the AI service's comes through
        `answer` instead (T025). A reaction or discard remark still waiting for the AI is
        said first, written; a question or nudge is no longer called for (T033C)."""
        if self.cue and self.cue.kind in ("reaction", "discarded"):
            self.cue_said(None, now_ns)
        self.cue = None
        revision = self.encounter.send_player_turn()
        self.lines.append(Line("you", text))
        turn = self.open_turn
        if self.busy or self.drink and not self.served or turn and turn.busy_ns:
            self.busy_lines.append(len(self.lines) - 1)
        if turn:  # answered: the guest's wait is over
            turn.answered_ns = now_ns
            turn.started_ns = now_ns if turn.started_ns is None else turn.started_ns
        self._reply_due = (now_ns + REPLY_DELAY_NS, revision) if scripted else None
        self._active_ns = now_ns
        self._after += self.finished(now_ns)
        return revision

    def answer(self, revision: int, now_ns: int, reply: DialogueReply | None = None) -> bool:
        """The guest's reply to the player's message `revision`: the AI service's, already
        validated (T025), or with None the script's next line. False if it is stale (another
        message, or the guest has gone). Once the drink is finished the guest leaves instead,
        when the AI says they would or after `closing_exchanges` messages (B021, T022)."""
        if not self.encounter.receive_reply(revision):
            return False
        enough = self._after >= self.catalogue.balance.closing_exchanges
        waits = len(self.encounter.turns)
        if reply is None:
            self._reply(now_ns)
        elif self.finished(now_ns) and reply.intent == "finish_visit":  # its line the goodbye
            mood = reply.expression_id
            self._speak(reply.utterance, reply.new_revelations, now_ns, wait=False, mood=mood)
            self.leave(said=True)
        elif self.finished(now_ns) and enough:
            self._go(now_ns)
        else:
            if reply.order_proposal:
                self._settle_on(reply.order_proposal.recipe_id)
            self._speak(reply.utterance, reply.new_revelations, now_ns, mood=reply.expression_id)
            self._ask(reply.requests, live=True)  # checked on both sides already (T033B)
        if len(self.encounter.turns) > waits:  # the guest's reply waits for an answer (T033C)
            self.encounter.turns[-1].reply = True
        return True

    def face(self, now_ns: int, typing: bool = False) -> str:
        """How the guest looks now (T033): the newest line's mood unless it is neutral; else
        speaking while that line is being said (`SPEAK_NS_PER_CHAR`), listening (the
        thoughtful portrait, ASSET_SPEC) while the player types or a reply is on its way, else
        neutral."""
        if self.expression not in ("neutral", "speaking"):
            return self.expression
        said_ns, length = self._spoke
        if now_ns - said_ns < min(max(length * SPEAK_NS_PER_CHAR, SPEAK_NS[0]), SPEAK_NS[1]):
            return "speaking"
        if typing or self.encounter.talk is Talk.REQUEST_PENDING or self.cue:
            return "thoughtful"
        return "neutral"

    def update(self, now_ns: int, typing: bool = False, seeing: bool = True) -> None:
        """Advance to `now_ns`: the pour, the guest's wait for a reply while the player's
        chat field holds a draft (`typing`) or not, the guest's reply when due, the lines
        read while the newest is on screen (`seeing`; T021), and the guest leaving at a
        pause once the drink is finished (T022)."""
        if self.pour:
            self.pour.update(now_ns)
        if self.blend_ns is not None:
            self._blend(now_ns)
        if self.cue and (not self.ai_lines or now_ns - self.cue.since_ns >= CUE_WAIT_NS):
            self.cue_said(None, now_ns)  # the AI off, or too slow: the written line (T033C)
        self._wait(now_ns, typing)
        if typing:
            self._active_ns = now_ns
        due = self._reply_due
        if due is not None and now_ns >= due[0]:
            self._reply_due = None
            self.answer(due[1], now_ns)  # stale if the guest has left
        if seeing:
            self._see(now_ns)
        if self._paused(now_ns) and self.cue is None:
            self._go(now_ns)

    def _reply(self, now_ns: int) -> None:
        """The guest's answer: the script's next line for the stage; once those run out, the
        line for waiting or, served, for lingering over the drink. Once it is finished, the
        farewell instead when the lines have run out or after `closing_exchanges` messages
        (T022)."""
        lines = self.script.after_serving if self.served else self.script.before_serving
        enough = self._after >= self.catalogue.balance.closing_exchanges
        if self.finished(now_ns) and (enough or self._next_line >= len(lines)):
            self.leave()
        elif self._next_line < len(lines):
            self._guest_says(lines[self._next_line])
            self._next_line += 1
        elif self.served:
            self._guest_says(self._variant("lingering", self.script.lingering))
        else:
            self._guest_says(self._variant("waiting", self.script.waiting))

    def _paused(self, now_ns: int) -> bool:
        """The drink is finished and the talk has paused for `closing_pause_ms`: no message,
        no reply on its way and nothing typed since it was finished or since the last line
        (T022)."""
        if self.gone or self.encounter.talk is Talk.REQUEST_PENDING or not self.finished(now_ns):
            return False
        since = max(self._active_ns, self.served_ns + self.script.drink_ms * NS_PER_MS)
        return now_ns - since >= self.catalogue.balance.closing_pause_ms * NS_PER_MS

    def _wait(self, now_ns: int, typing: bool) -> None:
        """The guest waiting for a reply (T021, B020, T033C): time with a draft in the chat
        field is not silence, nor, below level 8, time with the hands busy (D050, D057). Once
        the silence after the guest's reply to the player reaches `question_after_ms`, they let
        that wait go and ask a question of their own (`_question`), waiting for its answer
        instead; once any line's reaches the reply grace, they say the script's `nudge`. Each
        at most its cap a visit."""
        dt, self._now = max(now_ns - self._now, 0), now_ns
        turn = self.open_turn
        if turn is None or self.gone:
            return
        if typing and turn.started_ns is None:
            turn.started_ns = now_ns
        if self.busy:
            turn.busy_ns += dt
        if not typing and not (self.busy and self._busy_pauses):
            turn.silent_ns += dt
        if self.cue:  # a line already on its way
            return
        b = self.catalogue.balance
        cap = min(self.guest.curiosity, b.max_questions)
        if (
            turn.reply
            and turn.silent_ns >= b.question_after_ms * NS_PER_MS
            and self._questions < cap
        ):
            question = self._question()  # the AI writes new ones when the written run out
            if question or self.ai_lines:
                turn.ended_ns = now_ns
                self._questions += 1
                self._unbidden("question", question, now_ns)  # its own wait
                return
        if not turn.nudged and turn.silent_ns >= b.reply_grace_ms * NS_PER_MS:
            turn.nudged = True
            if self._nudges < b.max_nudges:
                self._nudges += 1
                self._unbidden("nudge", self._variant("nudge", self.script.nudge), now_ns)

    @property
    def _busy_pauses(self) -> bool:
        """Busy hands pause the guest's wait at beginner levels only (D050, D057)."""
        p = self.catalogue.progression
        return (
            self.progress is None
            or p is None
            or progression.band(p, self.progress.level) == "beginner"
        )

    def _question(self) -> Localized | None:
        """The guest's next written question for the bartender (T033C): the first of their
        questions for the relationship stage they have not asked, on an earlier visit or in this
        one; None once all are asked (the user's request 2026-12-07: never the same twice)."""
        said = {*self.asked_before, *(line.text for line in self.lines)}
        pool = self.guest.questions.get(self.stage or "", ())
        return next((q for q in pool if getattr(q, self.language) not in said), None)

    def _see(self, now_ns: int) -> None:
        """The newest line is on screen: every line is read, the guest's reply too."""
        self.seen = len(self.lines)
        if (turn := self.open_turn) and turn.read_ns is None:
            turn.read_ns = now_ns
        if self.encounter.talk is Talk.RESPONSE_AVAILABLE:
            self.encounter.read_reply()

    def _go(self, now_ns: int) -> None:
        """The game ends the visit (T022): at a pause, or after the last exchanges. With
        `ai_lines` the guest's farewell waits for the AI's words (T033C), and they go once it is
        said; else the written farewell at once."""
        if self.ai_lines:
            self.cue = Cue("farewell", self.script.farewell, None, now_ns)
        else:
            self.leave()

    def leave(self, said: bool = False) -> VisitRecord:
        """The guest says goodbye and goes; the visit is over (T022). Closing the bar ends it
        this way too, with the written farewell. `said`: the goodbye was just said (the AI's,
        T033C). A drink not served is thrown out with its glass; a served one's glass stays on
        the counter, empty, until the bar is cleared (`clear_bar`)."""
        if not self.gone:
            self.left_ns, self.cue = self._now, None
            if not said:
                self._guest_says(self.script.farewell, wait=False)
            self.shake = self.stir = self.pour = self.target = None  # nobody waits
            self.muddle = self.blend_ns = None
            self.put_down()
            if self.drink and not self.served:  # left unfinished: thrown out (T020)
                self.drink.glass_id = self.glass_id
                self.encounter.move_drink(DrinkState.DISCARDED)
            if not self.served:
                self.glass_id, self.vessels["glass"] = None, Vessel("glass", 0)
            self.encounter.move(Phase.DEPARTING)
            self.encounter.move(Phase.CLOSED)
        return self.record

    # --- the drink ---
    def choose_recipe(self, recipe_id: str) -> None:
        """Pin an unlocked recipe to the card (T018), or change the pin, at any time before
        the drink is served (D057): it says what the drink is to be judged as."""
        if self.served:
            raise InvalidTransition("the drink is served")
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
        if held.total_ul or held.ice or held.pieces or (self.drink and self.drink.garnishes):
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

    def pick_bottle(self, ingredient_id: str, bottle_id: str | None = None) -> None:
        """Pick a bottle to pour: `bottle_id`, else the ingredient's house pour with some left
        (D048). Picking it again puts it down; in the pour view, a new bottle is brought to
        the same vessel."""
        self._check_open()
        if ingredient_id not in self.catalogue.ingredients:
            raise ValueError(f"unknown ingredient {ingredient_id!r}")
        item = bottle_id or pour_from(self.catalogue, ingredient_id, self.left)
        if self.catalogue.items.get(item) != ingredient_id:
            raise ValueError(f"{item!r} is not a bottle of {ingredient_id!r}")
        if self.pouring:
            return  # both hands are on the pour
        same = ingredient_id == self.bottle and self.target is None
        if not same:
            self._in_stock(item)
        self.put_down()
        self.bottle, self.item = (None, None) if same else (ingredient_id, item)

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
        self.check_tool("bar_spoon")
        if not self.pouring:
            spoon = not self.spoon
            self.put_down()
            self.spoon = spoon

    def pick_muddler(self) -> None:
        """Pick the muddler to press the pieces in a vessel with (picking it again puts it
        back; T017C)."""
        self._check_open()
        self.check_tool("muddler")
        if not self.pouring:
            muddler = not self.muddler
            self.put_down()
            self.muddler = muddler

    def put_down(self) -> None:
        self.bottle = self.item = self.ice = self.source = self.garnish = self.pick = None
        self.tipping = self.spoon = self.muddler = False
        self.skewered = []

    def pick_ice(self, kind: IceKind) -> None:
        """Take the tongs with a big cube, or the scoop with small cubes or crushed ice, for
        one vessel (T017)."""
        self._check_open()
        if kind not in ICE_UL:
            raise ValueError(f"unknown ice {kind!r}")
        if kind == "crushed":
            self.check_tool("crushed_ice")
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
        """Take a garnish from its container at the work station, for the glass (D031); the
        same one again puts it back (T017C)."""
        self._check_open()
        self._garnish(garnish_id)
        if not self.pouring:
            same = garnish_id == self.garnish
            if not same:
                self._in_stock(garnish_id)
            self.put_down()
            self.garnish = None if same else garnish_id

    def _garnish(self, garnish_id: str) -> None:
        found = self.catalogue.ingredients.get(garnish_id)
        if found is None or found.category != "garnish":
            raise ValueError(f"unknown garnish {garnish_id!r}")

    def drop(self, vessel: str, now_ns: int) -> None:
        """Drop the garnish in hand into `vessel` (the shaker while open, the mixing glass,
        the blender or the glass), to muddle or to float; recorded as it goes in, and the
        next piece stays in hand (T017C). A rim's coating goes only on the rim."""
        self._check_open()
        if self.garnish is None or vessel not in DROPPED_IN or self.garnish in RIMS:
            raise InvalidTransition("no piece in hand, or not where it goes")
        if not self.can_pour_into(vessel, now_ns):
            raise InvalidTransition("the shaker is closed, or there is no glass")
        self._in_stock(self.garnish)
        into = self.vessels[vessel]
        self._assemble(now_ns)
        ms = now_ns // NS_PER_MS
        self._record(Technique.DROP, ms, ms, self.garnish, vessel=into.vessel_id)
        into.pieces.append(self.garnish)

    def pick_pick(self, kind: str) -> None:
        """Take a cocktail pick to skewer garnishes on (T017C); the same again puts it back."""
        self._check_open()
        if kind not in PICKS:
            raise ValueError(f"unknown pick {kind!r}")
        self.check_tool("picks")
        if not self.pouring:
            same = kind == self.pick
            self.put_down()
            self.pick = None if same else kind

    def skewer(self, garnish_id: str) -> bool:
        """Skewer a garnish on the pick in hand; False if the pick is full or it is a rim's
        coating."""
        self._check_open()
        self._garnish(garnish_id)
        if self.pick is None:
            raise InvalidTransition("no pick in hand")
        if garnish_id in RIMS or len(self.skewered) >= ON_A_PICK:
            return False
        self._in_stock(garnish_id)
        self.skewered.append(garnish_id)
        return True

    def add_pick(self, now_ns: int) -> bool:
        """Put the pick in hand in the glass with what is on it, each garnish recorded on
        that pick; False with nothing on it (still in hand)."""
        self._check_open()
        if self.pick is None or self.glass_id is None:
            raise InvalidTransition("no pick in hand, or no glass for it")
        if not self.skewered:
            return False
        if self.drink is None:  # a garnish first: the drink is started
            self._assemble(now_ns)
        ms = now_ns // NS_PER_MS
        for garnish in self.skewered:
            self._record(Technique.GARNISH, ms, ms, garnish, vessel=self.glass_id, pick=self.pick)
        self.pick, self.skewered = None, []
        return True

    def add_garnish(self, vessel: str, now_ns: int) -> bool:
        """Put the garnish in hand on the glass, recorded as it goes on; False if
        GARNISH_PIECES of it are on it already (still in hand)."""
        self._check_open()
        if self.garnish is None or vessel != "glass" or self.glass_id is None:
            raise InvalidTransition("no garnish in hand, or no glass for it")
        if self.drink and self.drink.garnishes.count(self.garnish) >= GARNISH_PIECES:
            return False
        self._in_stock(self.garnish)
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
        """Tilt the bottle over the target and pour, until it runs dry (T031); False outside
        the pour view, OutOfStock if none is left."""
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
                self._in_stock(self.item)
                self._assemble(now_ns)
                left = self.left(self.item)
                self.pour = Pour(self.bottle, into, now_ns, limit_ul=left, item_id=self.item)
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
                item=pour.item_id,
            )
        return pour.spilled_ul

    def finish_pour(self, now_ns: int) -> bool:
        """Leave the pour view and put the bottle back; False if it was not open."""
        self.end_pour(now_ns)
        was_open, self.target = self.target is not None, None
        if was_open:
            self.bottle = self.item = self.source = None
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
            shaker = self.vessels["shaker"]
            water = dilute(shaker, Technique.SHAKE, metrics.active_ms, shake.intensity)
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
            water = dilute(stirred, Technique.STIR, metrics.active_ms)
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

    def start_muddle(self, vessel: str, now_ns: int, at: tuple[float, float]) -> bool:
        """Put the picked muddler into `vessel` (the shaker while open, the mixing glass or
        the glass) to press its pieces by moving the pointer down and up from pointer point
        `at` (T017C); False without the muddler, elsewhere, or with no pieces in it."""
        self._check_open()
        if not (self.muddler and vessel in MUDDLED_IN and self.vessels[vessel].pieces):
            return False
        if not self.can_pour_into(vessel, now_ns):
            return False
        if not self.mixing:
            self.encounter.move_drink(DrinkState.MIXING)
            self.muddle, self.muddling = Muddle(at, now_ns), vessel
        return True

    def muddle_move(self, at: tuple[float, float]) -> None:
        """The pointer moved while muddling."""
        if self.muddle:
            self.muddle.move(at)

    def end_muddle(self, now_ns: int) -> PreparationEvent | None:
        """Let go: the muddler goes back. Returns the recorded muddling, or None if it never
        pressed."""
        if self.muddle is None:
            return None
        muddle, self.muddle, self.muddler = self.muddle, None, False
        if muddle.presses:
            pressed = self.vessels[self.muddling]
            pressed.pressed += muddle.presses
            start, end = muddle.start_ns // NS_PER_MS, now_ns // NS_PER_MS
            vessel = pressed.vessel_id
            self._record(Technique.MUDDLE, start, end, vessel=vessel, presses=muddle.presses)
        self._mixed()
        return self.drink.events[-1] if muddle.presses else None

    def start_blend(self, now_ns: int) -> bool:
        """Hold the blender's switch (T017C): its ice turns to slush over the hold
        (systems/ice.py) and its pieces are pureed; False if its jar holds nothing."""
        self._check_open()
        jar = self.vessels["blender"]
        if not (jar.total_ul or jar.ice_ul or jar.pieces):
            return False
        if not self.mixing:
            self.encounter.move_drink(DrinkState.MIXING)
            self.blend_ns, self._blended_ms, self._blend_water = now_ns, 0, 0
        return True

    def _blend(self, now_ns: int) -> None:
        """Blend the jar's ice up to `now_ns`, from the hold's total time (any frame rate)."""
        ms = max(now_ns - self.blend_ns, 0) // NS_PER_MS
        jar = self.vessels["blender"]
        self._blend_water += dilute(jar, Technique.BLEND, ms - self._blended_ms)
        self._blended_ms = ms

    def end_blend(self, now_ns: int) -> PreparationEvent | None:
        """Let go of the switch. Returns the recorded blend, or None if it never ran."""
        if self.blend_ns is None:
            return None
        self._blend(now_ns)
        start, self.blend_ns = self.blend_ns // NS_PER_MS, None
        if self._blended_ms:
            self.vessels["blender"].pieces.clear()  # pureed
            water, end = self._blend_water, now_ns // NS_PER_MS
            self._record(Technique.BLEND, start, end, vessel="blender", dilution=water)
        self._mixed()
        return self.drink.events[-1] if self._blended_ms else None

    def _stop_mixing(self, now_ns: int) -> None:
        self.end_shake(now_ns)
        self.end_stir(now_ns)
        self.end_muddle(now_ns)
        self.end_blend(now_ns)

    def _mixed(self) -> None:
        """Mixing stopped: ready if it was ever mixed, else back to adding ingredients."""
        self.encounter.move_drink(
            DrinkState.READY if mixed_ms(self.drink) else DrinkState.ASSEMBLING
        )

    def serve(self, now_ns: int) -> Outcome:
        """Hand over the glass (D031); the guest reacts as it reaches them. Needs something
        in the glass: a shaken or stirred drink is strained into it first."""
        self._check_open()
        if self.recipe_id is None:
            raise InvalidTransition("no recipe pinned")  # what it is to be judged as (D057)
        if not self.vessels["glass"].total_ul:
            raise InvalidTransition("nothing in the glass")
        self.finish_pour(now_ns)
        self._stop_mixing(now_ns)
        self.put_down()
        self._in_glass = dict(self.vessels["glass"].contents)
        if self.drink.state is not DrinkState.READY:
            self.encounter.move_drink(DrinkState.READY)
        self._record(Technique.SERVE, now_ns // NS_PER_MS, now_ns // NS_PER_MS)
        self.drink.glass_id = self.glass_id
        drink = self.encounter.move_drink(DrinkState.SERVED)
        level = self.progress.level if self.progress else None  # the shake style asked (T032)
        self.evaluation = evaluate(self.catalogue, self.recipe, drink, self.order, level)
        self.outcome, self.served_ns = self.evaluation.outcome, now_ns
        mood = {Outcome.PLEASED: "pleased", Outcome.UNFINISHED: "concerned"}  # (T033)
        reaction = self._variant(self.outcome, getattr(self.script.reactions, self.outcome))
        self._unbidden("reaction", reaction, now_ns, mood.get(self.outcome, "disappointed"))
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
        self._stop_mixing(now_ns)
        self.put_down()
        self.drink.glass_id = self.glass_id
        self.encounter.move_drink(DrinkState.DISCARDED)
        self._clear_counter()
        self._remark(self._variant("discarded", self.script.discarded), now_ns)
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
            "blender": Vessel("blender", BLENDER_UL),  # its jar (T017C)
            "glass": Vessel("glass", 0),  # no glass yet: nothing goes in
        }
        self.shaker_top = ShakerTop()  # open: the strainer and cap beside the tin

    def _check_open(self) -> None:
        if not self.arrived:
            raise InvalidTransition("the guest has not come in yet")  # (T033C)
        if self.served or self.gone:
            raise InvalidTransition("this visit's drink is already served")

    def _assemble(self, now_ns: int) -> None:
        """Back to adding ingredients: start the drink, or stop mixing it."""
        if self.drink is None or self.drink.state is not DrinkState.ASSEMBLING:
            self._stop_mixing(now_ns)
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
        presses=None,
        pick=None,
        item=None,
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
                presses=presses,
                pick=pick,
                item_id=item,
            )
        )

    def _guest_says(
        self, line: Localized, now_ns: int | None = None, wait=True, mood: str | None = None
    ) -> None:
        """The guest's scripted line, in the save's language; unless `mood` is given, said
        with concern if it tells a private fact, else neutral (T033)."""
        reveals = getattr(line, "reveals", ())
        if mood is None:
            private = {f.fact_id for f in self.guest.private_facts}
            mood = "concerned" if private.intersection(reveals) else "neutral"
        self._speak(getattr(line, self.language), reveals, now_ns, wait, mood)
        self._ask(getattr(line, "asks", ()))

    def _ask(self, asks, live: bool = False) -> None:
        """The changes the guest asks for as they say them (T033B), kept on their named order
        unless the drink has been served, at most MAX_ASKED: a script's for the recipe their
        script names; the AI's (`live`) for any, if the bar can follow them now. Never shown
        before the drink is judged (D054)."""
        if not asks or self.served or self.order.kind != "named" or not (live or self._asks):
            return
        have = {a.key for a in self.order.adjustments}
        new = [a for a in asks if a.key not in have and (not live or self._can_follow(a))]
        new = new[: max(MAX_ASKED - len(have), 0)]
        self.order = self.order.model_copy(update={"adjustments": (*self.order.adjustments, *new)})

    def silence(self) -> int:
        """What the guest's long waits cost the conversation at the player's level (T033C,
        systems/rapport.py `silence`): taken off its score only if it is judged."""
        level = self.progress.level if self.progress else None
        end = self.left_ns if self.left_ns is not None else self._now
        return silence(self.catalogue.progression, level, self.encounter.turns, end)

    @property
    def tidy(self) -> bool:
        """Whether the bar is clear: nothing in hand, the shaker open, the mixing tools empty,
        and no glass left behind by a guest who has gone."""
        tools = ("jigger", "shaker", "mixing_glass", "blender")
        empty = all(
            not (v.contents or v.ice_ul or v.pieces) for k, v in self.vessels.items() if k in tools
        )
        held = self.bottle or self.ice or self.garnish or self.pick or self.tipping or self.source
        held = held or self.spoon or self.muddler
        return (
            empty
            and not held
            and not self.shaker_top.strainer.on
            and not (self.gone and self.glass_id)
        )

    def clear_bar(self, now_ns: int) -> bool:
        """Clear the bar once the drink is served (the user's request 2026-12-07): what is in
        hand put down, the jigger, shaker, mixing glass and blender emptied, the shaker open;
        the glass too once the guest has gone (one still drinking keeps theirs). What stayed
        behind was counted as wasted when the drink was served. False before serving."""
        if not self.served:
            return False
        self.put_down()
        glass, kept = self.glass_id, self.vessels["glass"]
        self._clear_counter()
        if not self.gone:
            self.glass_id, self.vessels["glass"] = glass, kept
        return True

    def _settle_on(self, recipe_id: str) -> None:
        """The guest settles on a recipe the AI proposed, checked on both sides (T025). One
        who asked for a recommendation: the order stays a recommendation for scoring. One who
        named a drink and agrees to the bartender's suggestion of another (D055): their order
        becomes that drink until it is served, keeping only the requests that fit it. Nothing
        is pinned to the card: only the player pins (D057)."""
        if recipe_id not in self.available or self.served:
            return
        if self.order.kind == "named" and recipe_id != self.order.recipe_id:
            recipe = self.catalogue.recipes[recipe_id]
            kept = [a for a in self.order.adjustments if not problems(self.catalogue, recipe, [a])]
            self.order = self.order.model_copy(
                update={"recipe_id": recipe_id, "adjustments": tuple(kept)}
            )
            self._asks = self._asks and recipe_id == self.script.recipe_id

    def _can_follow(self, ask: Adjustment) -> bool:
        """Whether a garnish or an addition asked for is open and in stock (an amount, a
        method or the ice always can be: the backend offers only methods it can make)."""
        if ask.ingredient_id is None or ask.kind == "amount":
            return True
        items = self.catalogue.items_of.get(ask.ingredient_id, [ask.ingredient_id])
        if self.stock is None:
            return self.progress is None or any(self.progress.item(i) for i in items)
        left = self._lefts()
        return any(left(i) > 0 for i in items)

    def _speak(
        self, text: str, reveals, now_ns: int | None = None, wait=True, mood: str = "neutral"
    ) -> None:
        """The guest says `text` with `mood`, telling the facts `reveals`; unless they are
        leaving (`wait` False), they wait for a reply from it, if not waiting already (T021)."""
        now_ns = self._now if now_ns is None else now_ns
        self.lines.append(Line("guest", text))
        self.expression, self._spoke = mood, (now_ns, len(text))
        for fact in reveals:
            if fact not in self.facts and fact not in self.known:
                self.facts.append(fact)
                self.fact_lines[fact] = len(self.lines) - 1
        self._active_ns = now_ns
        if wait and self.open_turn is None:
            self.encounter.turns.append(GuestTurn(now_ns))

    def _remark(self, line: Localized, now_ns: int | None = None) -> None:
        """A remark on a discarded drink: at most `max_unprompted` in a visit (T022; nudges
        have their own cap since T033C)."""
        if self._unprompted < self.catalogue.balance.max_unprompted:
            self._unprompted += 1
            self._unbidden("discarded", line, now_ns)

    def _variant(self, kind: str, line: Localized) -> Localized:
        """The script's `line`, or one of the guest's other ways to say it (T033C): in turn,
        each visit starting further on, so the same is never said twice in a row."""
        lines = (line, *self.guest.variants.get(kind, ()))
        turn = self.meeting - 1 + self._said[kind]
        self._said[kind] += 1
        return lines[turn % len(lines)]

    def _unbidden(
        self,
        kind: str,
        line: Localized | None,
        now_ns: int | None = None,
        mood: str | None = None,
    ) -> None:
        """A line nobody asked for (T033C): with `ai_lines`, held as `cue` for the bar to have
        the AI write it; else the written `line` at once (if there is one)."""
        now_ns = self._now if now_ns is None else now_ns
        if self.ai_lines:
            self.cue = Cue(kind, line, mood, now_ns)
        elif line is not None:
            self._guest_says(line, now_ns, mood=mood)

    def cue_said(self, reply: DialogueReply | None, now_ns: int) -> bool:
        """The guest says the waiting `cue` (T033C): the AI's line, already validated, with its
        expression unless the cue has its own mood, and the facts it tells; with None the
        written line. False if none waits or the guest has gone."""
        cue, self.cue = self.cue, None
        if cue is None or self.gone:
            return False
        if cue.kind == "farewell":  # said, the guest goes
            if reply is None:
                self.leave()
            else:
                mood = reply.expression_id
                self._speak(reply.utterance, reply.new_revelations, now_ns, wait=False, mood=mood)
                self.leave(said=True)
        elif reply is None and cue.line is None:
            return False  # no written line: nothing is said
        elif reply is None:
            self._guest_says(cue.line, now_ns, mood=cue.mood)
        else:
            mood = cue.mood or reply.expression_id
            self._speak(reply.utterance, reply.new_revelations, now_ns, mood=mood)
        return True
