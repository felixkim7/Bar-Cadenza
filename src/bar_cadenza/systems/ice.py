"""Ice and dilution (T017, D031). No pygame.

Ice comes from the ice well at the work station: a big cube with the tongs, or a scoop of
small cubes or crushed ice. It goes into the shaker (while open), the mixing glass, the
blender's jar (T017C) or the glass, never the jigger, and takes room there, so a vessel with
ice overflows sooner.

Dilution is a documented approximation, not chemistry, provisional until playtests like the
shaking and stirring thresholds. Mixing a vessel that holds ice melts water into its
liquid, approaching a share of the liquid (water aside) as the mixing goes on:

- shaken: up to SHAKEN_MAX after SHAKE_FULL_MS of active shaking at intensity 0.5; harder
  shaking gets there faster (×0.5 at intensity 0 to ×1.5 at intensity 1);
- stirred (in the mixing glass, or built in the glass): up to STIRRED_MAX after
  STIR_FULL_MS of active stirring;
- blended (T017C): the ice turns to slush, as much as the liquid (BLENDED_MAX) after
  BLEND_FULL_MS with the switch held; the slush is counted as water;
- without ice, none; crushed ice melts twice as fast and a big cube half as fast as small
  cubes (MELT_SPEED, weighted by how much of each is in).

The water comes out of the ice (it is never more than the ice left), so the vessel's room
does not change. Mixing only counts its active time, so holding still melts nothing.
"""

from typing import Literal

from bar_cadenza.domain.catalogue import Technique
from bar_cadenza.systems.pouring import Vessel

IceKind = Literal["big", "small", "crushed"]
ICE_KINDS: tuple[IceKind, ...] = ("big", "small", "crushed")
# One big cube (5 cm, with the tongs), or one scoop: four small cubes (2.5 cm) or crushed.
ICE_UL: dict[str, int] = {"big": 125_000, "small": 60_000, "crushed": 60_000}
MELT_SPEED = {"big": 0.5, "small": 1.0, "crushed": 2.0}
ICED = ("shaker", "mixing_glass", "blender", "glass")  # where ice can go
WATER = "water"  # melted ice, in a vessel's contents beside the ingredients
SHAKEN_MAX, SHAKE_FULL_MS = 0.25, 10_000
STIRRED_MAX, STIR_FULL_MS = 0.20, 30_000
BLENDED_MAX, BLEND_FULL_MS = 1.0, 12_000
FULL = {
    Technique.SHAKE: (SHAKEN_MAX, SHAKE_FULL_MS),
    Technique.STIR: (STIRRED_MAX, STIR_FULL_MS),
    Technique.BLEND: (BLENDED_MAX, BLEND_FULL_MS),
}


def add_ice(vessel: Vessel, kind: IceKind) -> bool:
    """Put one big cube or one scoop in; False if it does not fit."""
    if ICE_UL[kind] > vessel.room_ul:
        return False
    vessel.ice[kind] = vessel.ice.get(kind, 0) + ICE_UL[kind]
    vessel.ice_order.append(kind)
    return True


def dilute(vessel: Vessel, how: Technique, active_ms: int, intensity: float = 0.5) -> int:
    """`vessel` was shaken, stirred or blended (`how`) `active_ms` more: melt its ice into
    water toward the share for that much mixing. Returns the µl of water it gained (0 without
    ice)."""
    if not vessel.ice_ul or not active_ms:
        return 0
    speed = sum(MELT_SPEED[k] * ul for k, ul in vessel.ice.items()) / sum(vessel.ice.values())
    shaken = how is Technique.SHAKE
    vessel.chill_ms += active_ms * speed * ((0.5 + intensity) if shaken else 1.0)
    share, full = FULL[how]
    water = vessel.contents.get(WATER, 0)
    target = round(share * (vessel.total_ul - water) * min(vessel.chill_ms / full, 1.0))
    melted = min(max(target - water, 0), vessel.ice_ul)
    if melted:
        vessel.contents[WATER] = water + melted
        vessel.melted_ul += melted
    return melted
