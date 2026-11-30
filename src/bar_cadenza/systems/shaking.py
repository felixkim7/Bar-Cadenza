"""Shaking (T015, B016): what the pointer does while the shaker is held, on two axes.

The bartender is seen from the side: up/down on screen is up/down, and left/right is front/
back. A stroke ends where the pointer turns back on an axis after moving at least
MIN_TRAVEL, so jitter and drifting one way are not strokes. Every pointer position counts
(not frames), in the 1280×720 layout and in game time, so frame rate and window size do not
change the result. Caps keep a wild flick or a jump of the pointer from dominating. The style
(pattern, levels, strength) is read from the metrics for feedback now and scoring later. All
values are provisional, calibrated in playtests (B016). No pygame.
"""

import math
from dataclasses import dataclass

from bar_cadenza.domain.encounter import ShakeMetrics

NS_PER_MS = 1_000_000
MIN_TRAVEL = 12  # px back from the furthest point before a turn counts
MAX_STROKE = 200  # px: a longer stroke counts as this long
MAX_JUMP = 240  # px between two pointer positions: the pointer jumped, it was not a stroke
MAX_GAP_MS = 600  # longer between strokes is a pause, not shaking
FULL_SPEED = 1_400  # px of strokes per second for intensity 1
LIVE_MS = 1_000  # the live meter looks this far back
LEVEL_GAP = 24  # px between the heights of turns that count as different levels
STEP = 8  # px: the path is followed this finely for its loops
CIRCULAR = 0.7  # circularity from which a shake is circular
STRENGTHS = ((0.3, "gentle"), (0.65, "standard"), (math.inf, "vigorous"))


@dataclass(frozen=True)
class Turn:
    t_ms: int
    at: float  # where on its axis it turned
    other: float  # the other axis there
    side: int  # +1: turned at a high point of the axis, -1: at a low one


class _Axis:
    """One coordinate: the furthest point in the current direction, and the turns."""

    def __init__(self, at: float, t_ms: int) -> None:
        self.turns: list[Turn] = []
        self.restart(at, t_ms)

    def restart(self, at: float, t_ms: int) -> None:
        self.direction, self.far = 0, Turn(t_ms, at, 0.0, 0)

    def move(self, at: float, other: float, t_ms: int) -> None:
        far = self.far
        if self.direction == 0:  # not moving yet: wait for a real stroke
            if abs(at - far.at) >= MIN_TRAVEL:
                self.direction = 1 if at > far.at else -1
                self.far = Turn(t_ms, at, other, self.direction)
        elif (at - far.at) * self.direction > 0:  # further the same way
            self.far = Turn(t_ms, at, other, self.direction)
        elif abs(at - far.at) >= MIN_TRAVEL:  # back far enough: it turned at `far`
            self.turns.append(far)
            self.direction = -self.direction
            self.far = Turn(t_ms, at, other, self.direction)

    def strokes(self, since_ms: int | None = None) -> list[float]:
        """Each stroke's counted length, between turns not a pause apart."""
        return [
            min(abs(b.at - a.at), MAX_STROKE)
            for a, b in zip(self.turns, self.turns[1:])
            if b.t_ms - a.t_ms <= MAX_GAP_MS and (since_ms is None or b.t_ms > since_ms)
        ]


class Shake:
    """One hold of the shaker, from `at` (a logical point) at `now_ns` (game time)."""

    def __init__(self, at: tuple[float, float], now_ns: int) -> None:
        t_ms = now_ns // NS_PER_MS
        self.start_ns, self.last = now_ns, at
        self.front_back, self.up_down = _Axis(at[0], t_ms), _Axis(at[1], t_ms)
        # The path, followed every STEP px: its turning (winding), signed area and length.
        self._origin = self._point = at
        self._segment: tuple[float, float] | None = None
        self._winding = self._area = self._length = 0.0

    def move(self, at: tuple[float, float], now_ns: int) -> None:
        t_ms = now_ns // NS_PER_MS
        if math.dist(at, self.last) > MAX_JUMP:  # the pointer jumped: go on from there
            self.front_back.restart(at[0], t_ms)
            self.up_down.restart(at[1], t_ms)
            self._point, self._segment = at, None
        else:
            self.front_back.move(at[0], at[1], t_ms)
            self.up_down.move(at[1], at[0], t_ms)
            self._follow(at)
        self.last = at

    def _follow(self, at: tuple[float, float]) -> None:
        sx, sy = at[0] - self._point[0], at[1] - self._point[1]
        step = math.hypot(sx, sy)
        if step < STEP:
            return
        if self._segment:
            px, py = self._segment
            self._winding += math.atan2(px * sy - py * sx, px * sx + py * sy)
        ox, oy = self._origin
        ax, ay, bx, by = self._point[0] - ox, self._point[1] - oy, at[0] - ox, at[1] - oy
        self._area += (ax * by - bx * ay) / 2
        self._length += step
        self._point, self._segment = at, (sx, sy)

    @property
    def active_ms(self) -> int:
        times = sorted(t.t_ms for t in (*self.front_back.turns, *self.up_down.turns))
        return sum(b - a for a, b in zip(times, times[1:]) if b - a <= MAX_GAP_MS)

    @property
    def intensity(self) -> float:
        """0..1: stroke travel per second of shaking, against FULL_SPEED."""
        active = self.active_ms
        travel = sum(self.front_back.strokes()) + sum(self.up_down.strokes())
        return min(travel * 1000 / active / FULL_SPEED, 1.0) if active else 0.0

    def intensity_now(self, now_ns: int) -> float:
        """The live meter: the last LIVE_MS of strokes."""
        since = now_ns // NS_PER_MS - LIVE_MS
        travel = sum(self.front_back.strokes(since)) + sum(self.up_down.strokes(since))
        return min(travel * 1000 / LIVE_MS / FULL_SPEED, 1.0)

    def metrics(self) -> ShakeMetrics:
        fb, ud = self.front_back.strokes(), self.up_down.strokes()
        loops = abs(self._winding) / (2 * math.pi)
        roundness = 4 * math.pi * abs(self._area) * loops / self._length**2 if self._length else 0
        return ShakeMetrics(
            active_ms=self.active_ms,
            strokes_up_down=len(self.up_down.turns),
            strokes_front_back=len(self.front_back.turns),
            reach_up_down=sum(ud) / len(ud) if ud else 0.0,
            reach_front_back=sum(fb) / len(fb) if fb else 0.0,
            circularity=min(roundness, 1.0),
            levels=_levels(self.front_back.turns),
        )


def _levels(turns: list[Turn]) -> int:
    """How many heights the front/back strokes turn at (a two- or three-level shake), on
    whichever end has more; a height needs a fair share of the turns. 0: too few turns."""
    if len(turns) < 4:
        return 0
    best = 1
    for side in (1, -1):
        heights = sorted(t.other for t in turns if t.side == side)
        least, groups, size = max(2, math.ceil(0.15 * len(heights))), 0, 0
        for a, b in zip(heights, [*heights[1:], math.inf]):
            size += 1
            if b - a > LEVEL_GAP:
                groups, size = groups + (size >= least), 0
        best = max(best, groups)
    return best


def pattern(m: ShakeMetrics) -> str:
    """Circular, or the axis with at least twice the travel, else diagonal."""
    if m.circularity >= CIRCULAR:
        return "circular"
    up = m.strokes_up_down * m.reach_up_down
    front = m.strokes_front_back * m.reach_front_back
    if up >= 2 * front:
        return "up_down"
    return "front_back" if front >= 2 * up else "diagonal"


def strength(intensity: float) -> str:
    return next(name for limit, name in STRENGTHS if intensity < limit)


def style(m: ShakeMetrics, intensity: float) -> tuple[str, int, str]:
    """(pattern, levels, strength); levels only for front/back or diagonal strokes, else 0."""
    shape = pattern(m)
    levels = m.levels if shape in ("front_back", "diagonal") and m.levels > 1 else 0
    return shape, levels, strength(intensity)
