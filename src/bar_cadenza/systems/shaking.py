"""Shaking (T015, B016): what the pointer does while the shaker is held, on two axes.

The bartender is seen from the side: up/down on screen is up/down, and left/right is front/
back. A stroke ends where the pointer turns back on an axis after moving at least
MIN_TRAVEL, so jitter and drifting one way are not strokes. Every pointer position counts
(not frames), in the 1280×720 layout and in game time, so frame rate and window size do not
change the result. Caps keep a wild flick or a jump of the pointer from dominating. The style
(pattern, levels, strength) is read live from the last second, so a change shows quickly; a
whole hold's pattern is the one shaken longest. The shaker's top (strainer, cap) goes on
before shaking and its cap comes off for serving (ShakerTop, D029). All values are
provisional, calibrated in playtests (B016). No pygame.
"""

import math
from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass
from itertools import groupby, pairwise

from bar_cadenza.domain.encounter import ShakeMetrics

NS_PER_MS = 1_000_000
MIN_TRAVEL = 12  # px back from the furthest point before a turn counts
MAX_STROKE = 200  # px: a longer stroke counts as this long
MAX_JUMP = 400  # px between two pointer positions: the pointer jumped, it was not a stroke
MAX_GAP_MS = 600  # longer between strokes is a pause, not shaking
FULL_SPEED = 1_400  # px of strokes per second for intensity 1
LIVE_MS = 1_000  # the live meter and style look this far back
LEVEL_TURNS = 12  # the live levels look at this many front/back turns
LEVEL_GAP = 24  # px between the heights of turns that count as different levels
STEP = 8  # px: the path is followed this finely for its loops
CIRCULAR = 0.7  # circularity from which a shake is circular
STRENGTHS = ((0.3, "gentle"), (0.65, "standard"), (math.inf, "vigorous"))
STRAINER_NS = 400_000_000  # the strainer goes onto the tin, or off it (D029)
CAP_NS = 300_000_000  # the cap goes onto the strainer, or off it


@dataclass(frozen=True)
class Move:
    """A part of the shaker's top going on (or off) from start_ns, for duration_ns."""

    on: bool = False
    start_ns: int = 0
    duration_ns: int = 0

    def done(self, now_ns: int) -> bool:
        return now_ns >= self.start_ns + self.duration_ns

    def progress(self, now_ns: int) -> float:
        """0: on the counter beside the tin, 1: on the shaker."""
        t = 1.0 if self.done(now_ns) else max(now_ns - self.start_ns, 0) / self.duration_ns
        return t if self.on else 1 - t


class ShakerTop:
    """The strainer and cap (D029). Closing puts the strainer on the tin, then the cap on the
    strainer; opening takes them off the other way round; picking the shaker to strain takes
    only the cap off (D031). The shaker is closed (to shake) or open (to pour into) only
    once the parts have landed."""

    def __init__(self) -> None:
        self.strainer = self.cap = Move()

    def moving(self, now_ns: int) -> bool:
        return not (self.strainer.done(now_ns) and self.cap.done(now_ns))

    def is_closed(self, now_ns: int) -> bool:
        return self.strainer.on and self.cap.on and not self.moving(now_ns)

    def is_open(self, now_ns: int) -> bool:
        return not (self.strainer.on or self.cap.on or self.moving(now_ns))

    def close(self, now_ns: int) -> bool:
        """The strainer goes on, then the cap; with only the strainer on (strained from),
        just the cap."""
        if self.moving(now_ns) or self.cap.on:
            return False
        if not self.strainer.on:
            self.strainer = Move(True, now_ns, STRAINER_NS)
            now_ns += STRAINER_NS
        self.cap = Move(True, now_ns, CAP_NS)
        return True

    def open(self, now_ns: int) -> bool:
        """The cap comes off, then the strainer; with only the strainer on, just that."""
        if self.moving(now_ns) or not self.strainer.on:
            return False
        if self.cap.on:
            self.cap = Move(False, now_ns, CAP_NS)
            now_ns += CAP_NS
        self.strainer = Move(False, now_ns, STRAINER_NS)
        return True

    def uncap(self, now_ns: int) -> None:
        """The cap comes off (once it has landed); the strainer stays on."""
        if self.cap.on:
            start = max(now_ns, self.cap.start_ns + self.cap.duration_ns)
            self.cap = Move(False, start, CAP_NS)

    def strain(self, now_ns: int) -> None:
        """Ready to strain through (D031): the cap comes off a closed shaker, the strainer
        goes onto an open one."""
        if self.cap.on:
            self.uncap(now_ns)
        elif not self.strainer.on and self.is_open(now_ns):
            self.strainer = Move(True, now_ns, STRAINER_NS)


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

    def strokes(self) -> list[float]:
        return _strokes(self.turns)


class Shake:
    """One hold of the shaker, from `at` (a logical point) at `now_ns` (game time)."""

    def __init__(self, at: tuple[float, float], now_ns: int) -> None:
        t_ms = now_ns // NS_PER_MS
        self.start_ns, self.last = now_ns, at
        self.front_back, self.up_down = _Axis(at[0], t_ms), _Axis(at[1], t_ms)
        self._run = 0  # a jump of the pointer starts a new run of the path
        self._path = [(t_ms, *at, 0)]  # the pointer every STEP px: t_ms, x, y, run

    def move(self, at: tuple[float, float], now_ns: int) -> None:
        t_ms = now_ns // NS_PER_MS
        if math.dist(at, self.last) > MAX_JUMP:  # the pointer jumped: go on from there
            self.front_back.restart(at[0], t_ms)
            self.up_down.restart(at[1], t_ms)
            self._run += 1
            self._path.append((t_ms, *at, self._run))
        else:
            self.front_back.move(at[0], at[1], t_ms)
            self.up_down.move(at[1], at[0], t_ms)
            if math.dist(at, self._path[-1][1:3]) >= STEP:
                self._path.append((t_ms, *at, self._run))
        self.last = at

    @property
    def active_ms(self) -> int:
        return _active_ms(self.front_back.turns, self.up_down.turns)

    @property
    def intensity(self) -> float:
        """0..1: stroke travel per second of shaking, against FULL_SPEED."""
        return _intensity(self.front_back.turns, self.up_down.turns)

    def intensity_now(self, now_ns: int) -> float:
        """The live meter: the same, over the strokes of the last LIVE_MS (0 once they are
        older). Per second of shaking, not per LIVE_MS, so it does not jump as a stroke
        enters or leaves the window."""
        now = now_ns // NS_PER_MS
        fb, ud, _ = self._window(now - LIVE_MS, now + 1)
        return _intensity(fb, ud)

    def live(self, now_ns: int) -> ShakeMetrics | None:
        """How it is being shaken now: the last LIVE_MS, and the levels of the last
        LEVEL_TURNS front/back turns. None: no stroke in that time."""
        now = now_ns // NS_PER_MS
        m = self._measure(now - LIVE_MS, now + 1)
        if not (m.reach_up_down or m.reach_front_back):
            return None
        return m.model_copy(update={"levels": _levels(self.front_back.turns[-LEVEL_TURNS:])})

    def metrics(self) -> ShakeMetrics:
        """The whole hold. Its pattern is the one shaken longest, read LIVE_MS at a time, so
        half up-down then half front-back is not taken for diagonal."""
        m = self._measure(-math.inf, math.inf)
        times = sorted(t.t_ms for t in (*self.front_back.turns, *self.up_down.turns))
        tally: Counter[str] = Counter()
        for start in range(times[0], times[-1] + 1, LIVE_MS) if times else ():
            part = self._measure(start, start + LIVE_MS)
            if part.reach_up_down or part.reach_front_back:
                tally[part.pattern] += part.active_ms
        if tally:
            m = m.model_copy(update={"pattern": tally.most_common(1)[0][0]})
        return m

    def _window(self, since_ms: float, until_ms: float):
        """The turns of each axis whose strokes end in [since, until) (so the turn before
        too), and the path in it."""

        def turns(axis: _Axis) -> list[Turn]:
            items = axis.turns
            first = bisect_left(items, since_ms, key=lambda t: t.t_ms)
            return items[max(first - 1, 0) : bisect_left(items, until_ms, key=lambda t: t.t_ms)]

        path = self._path
        first = bisect_left(path, since_ms, key=lambda p: p[0])
        points = path[first : bisect_left(path, until_ms, key=lambda p: p[0])]
        return turns(self.front_back), turns(self.up_down), points

    def _measure(self, since_ms: float, until_ms: float) -> ShakeMetrics:
        fb, ud, points = self._window(since_ms, until_ms)
        fb_strokes, ud_strokes = _strokes(fb), _strokes(ud)
        roundness = _circularity(points)
        return ShakeMetrics(
            active_ms=_active_ms(fb, ud),
            strokes_up_down=len(ud),
            strokes_front_back=len(fb),
            reach_up_down=sum(ud_strokes) / len(ud_strokes) if ud_strokes else 0.0,
            reach_front_back=sum(fb_strokes) / len(fb_strokes) if fb_strokes else 0.0,
            circularity=roundness,
            levels=_levels(fb),
            pattern=_pattern(roundness, sum(ud_strokes), sum(fb_strokes)),
        )


def _spans(turns: list[Turn]) -> list[tuple[int, int, float]]:
    """Each stroke, between turns not a pause apart: start, end, counted length."""
    return [
        (a.t_ms, b.t_ms, min(abs(b.at - a.at), MAX_STROKE))
        for a, b in pairwise(turns)
        if b.t_ms - a.t_ms <= MAX_GAP_MS
    ]


def _strokes(turns: list[Turn]) -> list[float]:
    return [length for *_, length in _spans(turns)]


def _active_ms(*axes: list[Turn]) -> int:
    """Time spent in strokes on either axis, the two axes' overlaps counted once."""
    total, end = 0, -math.inf
    for start, stop in sorted((a, b) for turns in axes for a, b, _ in _spans(turns)):
        total += max(0, stop - max(start, end))
        end = max(end, stop)
    return total


def _intensity(front_back: list[Turn], up_down: list[Turn]) -> float:
    """0..1: stroke travel per second of shaking, against FULL_SPEED."""
    active = _active_ms(front_back, up_down)
    travel = sum(_strokes(front_back)) + sum(_strokes(up_down))
    return min(travel * 1000 / active / FULL_SPEED, 1.0) if active else 0.0


def _circularity(points) -> float:
    """4π·area·loops / length² of the path: 1 for round loops, 0 for straight strokes."""
    winding = area = length = 0.0
    for _, run in groupby(points, key=lambda p: p[3]):
        run = list(run)
        _, ox, oy, _ = run[0]
        last = None
        for (_, ax, ay, _), (_, bx, by, _) in pairwise(run):
            sx, sy = bx - ax, by - ay
            if last:
                winding += math.atan2(last[0] * sy - last[1] * sx, last[0] * sx + last[1] * sy)
            area += ((ax - ox) * (by - oy) - (bx - ox) * (ay - oy)) / 2
            length += math.hypot(sx, sy)
            last = (sx, sy)
    loops = abs(winding) / (2 * math.pi)
    return min(4 * math.pi * abs(area) * loops / length**2, 1.0) if length else 0.0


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


def _pattern(circularity: float, up: float, front: float) -> str:
    """Circular, or the axis with at least twice the stroke travel, else diagonal."""
    if circularity >= CIRCULAR:
        return "circular"
    if up >= 2 * front:
        return "up_down"
    return "front_back" if front >= 2 * up else "diagonal"


def strength(intensity: float) -> str:
    return next(name for limit, name in STRENGTHS if intensity < limit)


def style(m: ShakeMetrics, intensity: float) -> tuple[str, int, str]:
    """(pattern, levels, strength); levels only for front/back or diagonal strokes, else 0."""
    levels = m.levels if m.pattern in ("front_back", "diagonal") and m.levels > 1 else 0
    return m.pattern, levels, strength(intensity)


def drink_style(events) -> tuple[str, int, str] | None:
    """How a drink was shaken, all its holds (SHAKE events) together, as `style`: the
    pattern shaken longest, the levels of the longest hold of it, and the strength of the
    intensity weighted by active time. None if it was not shaken."""
    shaken = [e for e in events if e.shake and e.shake.active_ms]
    if not shaken:
        return None
    tally: Counter[str] = Counter()
    for e in shaken:
        tally[e.shake.pattern] += e.shake.active_ms
    pattern = tally.most_common(1)[0][0]
    longest = max(
        (e for e in shaken if e.shake.pattern == pattern), key=lambda e: e.shake.active_ms
    )
    active = sum(e.shake.active_ms for e in shaken)
    return style(longest.shake, sum(e.intensity * e.shake.active_ms for e in shaken) / active)
