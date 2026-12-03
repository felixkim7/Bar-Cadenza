"""The conversation's score (T029, SCORING, D044): the game's own arithmetic on a checked
judgement (ai/rapport.py). The weights and bands are balance data, provisional until calibrated
(O009). No pygame.

The score is the weighted mean of the dimensions judged, 0 to 100. One without evidence is left
out, so a first visit loses nothing for continuity; how many lines were said, how long they
are and how long they took never enter. Without a judgement there is no score, never a zero:
the tip is the neutral one (D043). Silence costs nothing (D044, for now).
"""

from dataclasses import dataclass
from typing import Literal

from bar_cadenza.ai.rapport import MAX_LEVEL, RapportReply
from bar_cadenza.domain.catalogue import Balance
from bar_cadenza.domain.encounter import VisitRecord

Band = Literal["low", "neutral", "high"]


@dataclass(frozen=True)
class Rapport:
    score: int | None  # None: not judged
    band: Band  # which tip (T031); "neutral" when not judged
    why: str | None = None  # not judged: "offline", "silent", "insufficient" or a failure's reason
    reply: RapportReply | None = None


def not_judged(why: str, reply: RapportReply | None = None) -> Rapport:
    return Rapport(None, "neutral", why, reply)


def unjudgeable(visit: VisitRecord) -> str | None:
    """Why a finished visit is not sent for judging, or None: the scripts answered it, or the
    player said nothing."""
    if visit.mode == "offline":
        return "offline"
    return None if any(line.speaker == "you" for line in visit.lines) else "silent"


def assess(reply: RapportReply, balance: Balance) -> Rapport:
    """Score a checked judgement; not judged when too few dimensions have evidence."""
    levels = {name: judged.level for name, judged in reply if judged is not None}
    if len(levels) < balance.rapport_min_judged:
        return not_judged("insufficient", reply)
    weights = {name: getattr(balance, f"rapport_{name}") for name in levels}
    total = sum(weights[name] * level for name, level in levels.items())
    score = round(100 * total / (MAX_LEVEL * sum(weights.values())))
    band: Band = "neutral"
    if score < balance.rapport_low:
        band = "low"
    elif score >= balance.rapport_high:
        band = "high"
    return Rapport(score, band, None, reply)
