"""Measured pouring (T014): a bottle pours into a vessel at a steady rate while held. No pygame.

The amount comes from the total time since the pour began, never from summed frame steps, so
the same hold gives the same µl at any frame rate and no fraction of a µl is lost between
frames (DATA_MODELS). What does not fit a vessel spills and is counted. Since T017 a vessel
can hold ice, which takes room (systems/ice.py), and a shaken or stirred drink is strained
into the glass the same way, its ice left behind (D031).
"""

from dataclasses import dataclass, field

NS_PER_S = 1_000_000_000
# ponytail: one free-pour rate for every bottle; dashes (bitters) and per-bottle pourers
# come with the technique work (T016/T017) if playtests need them.
POUR_RATE_UL_PER_S = 20_000
STRAIN_RATE_UL_PER_S = 40_000  # ponytail: through a strainer, a tin pours about twice as fast
JIGGER_UL = 60_000  # ponytail: a single 60 ml measure; a double jigger needs its own art
TIN_UL = 750_000  # the shaker tin
MIXING_GLASS_UL = 500_000  # stirred drinks are mixed in it (T016)
BLENDER_UL = 2_000_000  # the blender's jar, 64 oz (T017C)


@dataclass
class Vessel:
    vessel_id: str
    capacity_ul: int
    contents: dict[str, int] = field(default_factory=dict)  # µl per ingredient (and water)
    ice: dict[str, int] = field(default_factory=dict)  # µl of ice put in, by kind (T017)
    ice_order: list[str] = field(default_factory=list)  # each scoop or cube's kind, as put in
    melted_ul: int = 0  # of that ice, melted into the contents as water
    chill_ms: float = 0.0  # how long it has been mixed with ice, weighted (systems/ice.py)
    pieces: list[str] = field(default_factory=list)  # garnish pieces dropped in (T017C)
    pressed: int = 0  # muddler presses on them; blending purees them (pieces emptied)

    @property
    def total_ul(self) -> int:
        """The liquid in it."""
        return sum(self.contents.values())

    @property
    def ice_ul(self) -> int:
        """The ice still in it."""
        return sum(self.ice.values()) - self.melted_ul

    @property
    def room_ul(self) -> int:
        return max(self.capacity_ul - self.total_ul - self.ice_ul, 0)

    def fill(self, ingredient_id: str, amount_ul: int) -> int:
        """Add what fits beside the ice; return the µl that spilled over the brim."""
        kept = min(amount_ul, self.room_ul)
        if kept:
            self.contents[ingredient_id] = self.contents.get(ingredient_id, 0) + kept
        return amount_ul - kept

    def empty(self) -> dict[str, int]:
        """Pour out the liquid; any ice stays."""
        contents, self.contents = self.contents, {}
        return contents


@dataclass
class Pour:
    """One held pour from a bottle into `vessel`, in simulation nanoseconds; with `limit_ul`,
    the bottle runs dry once that much has left it (T031)."""

    ingredient_id: str
    vessel: Vessel
    start_ns: int
    rate_ul_per_s: int = POUR_RATE_UL_PER_S
    poured_ul: int = 0  # left the bottle
    spilled_ul: int = 0  # of that, missed the vessel
    limit_ul: int | None = None  # what is left in stock
    item_id: str | None = None  # the inventory item it pours from: its bottle (D048)

    @property
    def dry(self) -> bool:
        return self.limit_ul is not None and self.poured_ul >= self.limit_ul

    @property
    def landed_ul(self) -> int:
        return self.poured_ul - self.spilled_ul

    @property
    def spills(self) -> dict[str, int]:
        return {self.ingredient_id: self.spilled_ul} if self.spilled_ul else {}

    def update(self, now_ns: int) -> None:
        total = self.rate_ul_per_s * max(now_ns - self.start_ns, 0) // NS_PER_S
        if self.limit_ul is not None:
            total = min(total, self.limit_ul)
        if total > self.poured_ul:
            self.spilled_ul += self.vessel.fill(self.ingredient_id, total - self.poured_ul)
            self.poured_ul = total


@dataclass
class Strain:
    """One held pour of `source`'s liquid through its strainer into `vessel` (D031): every
    ingredient in the share it had when the pour began, so the last drop leaves exactly; the
    ice stays behind."""

    source: Vessel
    vessel: Vessel
    start_ns: int
    rate_ul_per_s: int = STRAIN_RATE_UL_PER_S
    poured_ul: int = 0
    out: dict[str, int] = field(default_factory=dict)  # µl per ingredient that left
    spills: dict[str, int] = field(default_factory=dict)  # of that, missed the vessel

    def __post_init__(self) -> None:
        self.held = dict(self.source.contents)
        self.held_ul = sum(self.held.values())

    @property
    def dry(self) -> bool:
        """All it held has left."""
        return self.poured_ul >= self.held_ul

    @property
    def spilled_ul(self) -> int:
        return sum(self.spills.values())

    @property
    def landed_ul(self) -> int:
        return self.poured_ul - self.spilled_ul

    def update(self, now_ns: int) -> None:
        total = self.rate_ul_per_s * max(now_ns - self.start_ns, 0) // NS_PER_S
        self.poured_ul = min(total, self.held_ul)
        for iid, ul in self.held.items():
            due = ul * self.poured_ul // self.held_ul - self.out.get(iid, 0) if self.held_ul else 0
            if due <= 0:
                continue
            self.out[iid] = self.out.get(iid, 0) + due
            left = self.source.contents[iid] - due
            if left:
                self.source.contents[iid] = left
            else:
                del self.source.contents[iid]
            if spilled := self.vessel.fill(iid, due):
                self.spills[iid] = self.spills.get(iid, 0) + spilled
