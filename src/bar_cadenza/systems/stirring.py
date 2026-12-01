"""Stirring (T016, B017): the pointer going round the stirred vessel while the bar spoon is in
it. No pygame.

The player circles the pointer around the vessel (zoomed in on screen). Its angle about the
vessel's centre is followed step by step and unwrapped, so passing the 0°/360° line does not
break the count. The rules (all provisional until playtests, B017):
- within DEAD_ZONE px of the centre the angle is not read; leaving it, the count goes on from
  there;
- a step of more than MAX_STEP between two pointer positions is a jump of the pointer or a
  pass across the centre, and is not counted;
- going back counts nothing until the pointer is BACK from its furthest point: then the stir
  has turned round and a new stretch starts the other way, so jitter is ignored;
- a stretch one way counts only once it has gone a full turn, then all of it counts, so
  wiggles, part circles and strokes back and forth past the centre count nothing;
- a reversal is a counted stretch the other way from the last counted one;
- active time is the time spent going further round, gaps over MAX_GAP_MS left out.
Every pointer position counts (not frames), in the 1280×720 layout and in game time, so frame
rate and window size do not change the result.
"""

import math
from bisect import bisect_left

from bar_cadenza.domain.encounter import StirMetrics

NS_PER_MS = 1_000_000
DEAD_ZONE = 15  # px from the centre
MAX_STEP = math.pi / 2  # radians between two pointer positions
BACK = math.radians(30)  # back from the furthest point: the stir turned round
FULL = math.tau - 1e-9  # a stretch counts from a full turn (less float noise)
MAX_GAP_MS = 600  # longer without going further round is a pause, not stirring
LIVE_MS = 1_000  # the live speed looks this far back
FULL_SPEED = 3.0  # turns per second for a full meter


class Stir:
    """One stir, the spoon in the vessel: around `centre`, from `at` (logical points) at
    `now_ns` (game time). Angles are radians, clockwise on screen."""

    def __init__(self, centre: tuple[float, float], at: tuple[float, float], now_ns: int):
        self.centre, self.start_ns = centre, now_ns
        self.angle: float | None = None  # the pointer's last angle read (for the spoon)
        self.direction = 0  # +1 clockwise on screen, -1 counter-clockwise, 0 not yet
        self.origin_angle: float | None = None  # where the stretch going on started
        self._read: float | None = None  # the angle at the last position; None in the dead zone
        self._pos = 0.0  # how far round, unwrapped, jumps left out
        self._origin = self._far = 0.0  # the stretch's start and its furthest point
        self._far_angle: float | None = None
        self._far_ms = now_ns // NS_PER_MS
        self._last_ms: int | None = None  # the stretch's last step further round
        self._stretch_ms = 0
        self._counted = 0.0  # radians in finished stretches that counted
        self._active_ms = 0
        self._reversals = 0
        self._last_counted = 0  # the direction of the last counted stretch
        self._travel = 0.0  # every step further round, counted or not: the live speed
        self._trail = [(now_ns // NS_PER_MS, 0.0)]
        self.move(at, now_ns)

    def move(self, at: tuple[float, float], now_ns: int) -> None:
        t = now_ns // NS_PER_MS
        dx, dy = at[0] - self.centre[0], at[1] - self.centre[1]
        if math.hypot(dx, dy) < DEAD_ZONE:
            self._read = None
            return
        a, last = math.atan2(dy, dx), self._read
        self._read = self.angle = a
        if last is None:  # first reading, or back out of the dead zone: go on from here
            if self.direction == 0:
                self.origin_angle = self._far_angle = a
            return
        step = math.remainder(a - last, math.tau)
        if abs(step) > MAX_STEP:  # a jump, or across the centre
            return
        self._pos += step
        if self.direction == 0:  # not going round yet: wait until it has gone BACK one way
            if abs(self._pos - self._origin) >= BACK:
                self.direction = 1 if self._pos > self._origin else -1
                self._further(t, abs(self._pos - self._origin), a)
        elif (self._pos - self._far) * self.direction > 0:  # further the same way
            self._further(t, abs(self._pos - self._far), a)
        elif abs(self._pos - self._far) >= BACK:  # back far enough: it turned round at `far`
            self._end_stretch()
            self.direction = -self.direction
            self._origin, self.origin_angle = self._far, self._far_angle
            self._last_ms = self._far_ms  # the new stretch runs from the turn
            self._further(t, abs(self._pos - self._far), a)

    def _further(self, t: int, radians: float, angle: float) -> None:
        if self._last_ms is not None and t - self._last_ms <= MAX_GAP_MS:
            self._stretch_ms += t - self._last_ms
        self._last_ms = self._far_ms = t
        self._far, self._far_angle = self._pos, angle
        self._travel += radians
        self._trail.append((t, self._travel))

    def _end_stretch(self) -> None:
        span = abs(self._far - self._origin)
        if span >= FULL:
            self._counted += span
            self._active_ms += self._stretch_ms
            self._reversals += self._reversing()
            self._last_counted = self.direction
        self._stretch_ms = 0

    def _reversing(self) -> int:
        return int(self._last_counted != 0 and self.direction != self._last_counted)

    def _going(self) -> tuple[float, int, int]:
        """The stretch going on, once it counts: its radians, active ms and reversal."""
        span = abs(self._far - self._origin)
        if self.direction == 0 or span < FULL:
            return 0.0, 0, 0
        return span, self._stretch_ms, self._reversing()

    @property
    def rotations(self) -> float:
        """Full turns that counted, the stretch going on included once it counts."""
        return (self._counted + self._going()[0]) / math.tau

    @property
    def active_ms(self) -> int:
        return self._active_ms + self._going()[1]

    def metrics(self) -> StirMetrics:
        return StirMetrics(active_ms=self.active_ms, reversals=self._reversals + self._going()[2])

    def turns_per_s(self, now_ns: int) -> float:
        """How fast it is going round now: every step round in the last LIVE_MS, counted or
        not, so the meter moves from the first step."""
        since = now_ns // NS_PER_MS - LIVE_MS
        i = bisect_left(self._trail, since, key=lambda p: p[0])
        before = self._trail[i - 1][1] if i else self._trail[0][1]
        return (self._travel - before) / math.tau * 1000 / LIVE_MS

    def lap(self) -> tuple[float, bool]:
        """For the guide ring: how far round the stretch's current turn is (0..1), and
        whether the stretch counts yet (a full turn made)."""
        span = abs(self._far - self._origin) if self.direction else 0.0
        return (span % math.tau) / math.tau, span >= FULL
