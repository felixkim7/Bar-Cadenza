"""Muddling (T017C, D033): the muddler held on the pieces in a vessel, pressed by moving the
pointer down and back up. No pygame.

A press counts as the pointer goes DEPTH px below the highest point since the last press;
it must come back up RISE px from its lowest before the next one counts, so jitter and a
slow drift down count once. Every pointer position counts (not frames), in the 1280×720
layout, so frame rate and window size do not change the result. Provisional until
playtests, like the shaking and stirring thresholds.
"""

DEPTH = 24  # px down from the top: a press
RISE = 12  # px back up from the bottom before the next press


class Muddle:
    """One muddling, the muddler in the vessel from pointer point `at` at `now_ns`."""

    def __init__(self, at: tuple[float, float], now_ns: int) -> None:
        self.start_ns = now_ns
        self.presses = 0
        self.y = at[1]  # the pointer's last height: where the muddler's end is drawn
        self._top = self._bottom = at[1]
        self._down = False  # pressed, not come back up yet

    def move(self, at: tuple[float, float]) -> None:
        self.y = y = at[1]
        if self._down:
            self._bottom = max(self._bottom, y)
            if self._bottom - y >= RISE:  # back up: ready for the next press
                self._down, self._top = False, y
        else:
            self._top = min(self._top, y)
            if y - self._top >= DEPTH:  # pressed down
                self.presses += 1
                self._down, self._bottom = True, y
