"""Measured pouring (T014): a bottle pours into a vessel at a steady rate while held. No pygame.

The amount comes from the total time since the pour began, never from summed frame steps, so
the same hold gives the same µl at any frame rate and no fraction of a µl is lost between
frames (DATA_MODELS). What does not fit a vessel spills and is counted.
"""

from dataclasses import dataclass, field

NS_PER_S = 1_000_000_000
# ponytail: one free-pour rate for every bottle; dashes (bitters) and per-bottle pourers
# come with the technique work (T016/T017) if playtests need them.
POUR_RATE_UL_PER_S = 20_000
JIGGER_UL = 60_000  # ponytail: a single 60 ml measure; a double jigger needs its own art
TIN_UL = 750_000  # the shaker tin
MIXING_GLASS_UL = 500_000  # stirred drinks are mixed in it (T016)


@dataclass
class Vessel:
    vessel_id: str
    capacity_ul: int
    contents: dict[str, int] = field(default_factory=dict)  # µl per ingredient

    @property
    def total_ul(self) -> int:
        return sum(self.contents.values())

    def fill(self, ingredient_id: str, amount_ul: int) -> int:
        """Add what fits; return the µl that spilled over the brim."""
        kept = min(amount_ul, max(self.capacity_ul - self.total_ul, 0))
        if kept:
            self.contents[ingredient_id] = self.contents.get(ingredient_id, 0) + kept
        return amount_ul - kept

    def empty(self) -> dict[str, int]:
        contents, self.contents = self.contents, {}
        return contents


@dataclass
class Pour:
    """One held pour from a bottle into `vessel`, in simulation nanoseconds."""

    ingredient_id: str
    vessel: Vessel
    start_ns: int
    rate_ul_per_s: int = POUR_RATE_UL_PER_S
    poured_ul: int = 0  # left the bottle
    spilled_ul: int = 0  # of that, missed the vessel

    @property
    def landed_ul(self) -> int:
        return self.poured_ul - self.spilled_ul

    def update(self, now_ns: int) -> None:
        total = self.rate_ul_per_s * max(now_ns - self.start_ns, 0) // NS_PER_S
        if total > self.poured_ul:
            self.spilled_ul += self.vessel.fill(self.ingredient_id, total - self.poured_ul)
            self.poured_ul = total
