"""How the shaker in hand swings (T015, D029, B016): visual only. It hangs from the point where
it was grabbed as on a free hinge, turning against nothing but the hinge's friction. Gravity
and the hand's acceleration act on its weight and on its contents, which slide along it between
its ends, so its balance point moves as they do. It swings below the grip like a pendulum;
held by the bottom it falls over, its contents run to the cap end and it dangles. Nothing here
changes what a shake measures (systems/shaking.py reads the pointer). No pygame: positions are
pixels, y down."""

from __future__ import annotations

import math

G = 6867.0  # gravity, px/s² (981 cm/s² at about 7 px/cm, D024)
STEP_NS = 1_000_000  # fixed steps of game time: the swing is about the same at any frame rate
SHAKER_G = 350.0  # the shaker's own mass, g; its contents add 1 g per ml
BALANCE = 0.55  # the empty shaker's balance point, as a fraction of its length from the top
TRAVEL = (0.15, 0.92)  # how far up and down its length the contents slide
# Calibration knobs (playtests tune them): the hinge's friction, the liquid's drag on the
# contents and how much they bounce off an end.
FRICTION = 20e6  # g·px²/s per radian/s
DRAG = 6.0  # 1/s
BOUNCE = 0.3
MAX_ACCEL = 30 * G  # the hardest a hand moves it, px/s²: a pointer that jumps within a
# moment (a short frame, events bunched together) is felt over a few steps, not as a blow


class Swing:
    """The shaker in hand: its body runs from `top` to `bottom` (image y, upright), `width`
    wide, grabbed at `grip` (x from its centre line, image y), holding `contents_g` grams.
    `angle` is in radians, clockwise on screen (positive tips its top to the right)."""

    def __init__(
        self, top: float, bottom: float, width: float, grip: tuple[float, float], contents_g: float
    ):
        length = bottom - top
        self.grip = (min(max(grip[0], -width / 2), width / 2), min(max(grip[1], top), bottom))
        self.balance_y = top + BALANCE * length
        self.travel = (top + TRAVEL[0] * length, top + TRAVEL[1] * length)
        self.contents_g = contents_g
        self.own_inertia = SHAKER_G * (length**2 + width**2) / 12  # about its balance point
        self.angle = self.spin = 0.0
        self.slide, self.slide_v = self.travel[1], 0.0  # the contents rest at the bottom
        self._at: tuple[float, float] | None = None  # the grip's last point
        self._v = (0.0, 0.0)  # and velocity, px/s
        self._carry = 0  # game time not yet stepped, ns

    def advance(self, grip: tuple[float, float], dt_ns: int) -> None:
        """The grip has moved to `grip` over `dt_ns` of game time (at an even speed)."""
        if self._at is None or dt_ns <= 0:  # first frame, or paused: no motion felt
            self._at = grip
            return
        dt = dt_ns / 1e9
        v = ((grip[0] - self._at[0]) / dt, (grip[1] - self._at[1]) / dt)
        steps, self._carry = divmod(self._carry + dt_ns, STEP_NS)
        for _ in range(steps):
            self._step(v)
        self._at = grip

    def _step(self, v: tuple[float, float]) -> None:
        h = STEP_NS / 1e9
        ax, ay = (v[0] - self._v[0]) / h, (v[1] - self._v[1]) / h
        if (a := math.hypot(ax, ay)) > MAX_ACCEL:
            ax, ay = ax * MAX_ACCEL / a, ay * MAX_ACCEL / a
        self._v = (self._v[0] + ax * h, self._v[1] + ay * h)
        gx, gy = -ax, G - ay  # gravity as felt in the hand, which is accelerating
        s, c = math.sin(self.angle), math.cos(self.angle)
        # The contents slide: pushed along it, flung away from the grip as it turns, dragged.
        grip_x, grip_y = self.grip
        out = self.spin**2 * (self.slide - grip_y)
        self.slide_v += (gy * c - gx * s + out - DRAG * self.slide_v) * h
        self.slide += self.slide_v * h
        lo, hi = self.travel
        if not lo <= self.slide <= hi:
            self.slide = min(max(self.slide, lo), hi)
            self.slide_v *= -BOUNCE
        # Levers from the grip to the shaker's balance point and to its contents, upright,
        # weighted by their masses; turned with the shaker, gravity as felt turns it.
        own, held = self.balance_y - grip_y, self.slide - grip_y
        lx = -grip_x * (SHAKER_G + self.contents_g)
        ly = SHAKER_G * own + self.contents_g * held
        rx, ry = lx * c - ly * s, lx * s + ly * c
        inertia = (
            self.own_inertia
            + SHAKER_G * (grip_x**2 + own**2)
            + self.contents_g * (grip_x**2 + held**2)
        )
        torque = rx * gy - ry * gx - FRICTION * self.spin
        self.spin += torque / inertia * h
        self.angle += self.spin * h
