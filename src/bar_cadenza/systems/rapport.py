"""The conversation's score (T029, SCORING, D044): the game's own arithmetic on a checked
judgement (ai/rapport.py). The weights and bands are balance data, provisional until calibrated
(O009). No pygame.

The score is the weighted mean of the dimensions judged, 0 to 100. One without evidence is left
out, so a first visit loses nothing for continuity; how many lines were said, how long they
are and how long they took never enter. Without a judgement there is no score, never a zero:
the tip is the neutral one (D043). Since T033C (D050, D057) the game takes its own measure of
the guest's long waits off a judged score, by the level's band (`silence`, `less_silence`):
the judge sees no times (B030).
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Literal

from bar_cadenza.ai.rapport import MAX_LEVEL, RapportReply
from bar_cadenza.domain.catalogue import Balance, Progression
from bar_cadenza.domain.encounter import GuestTurn, VisitRecord
from bar_cadenza.systems.progression import band as level_band

NS_PER_S = 1_000_000_000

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
    return Rapport(score, band_of(score, balance), None, reply)


def band_of(score: int, balance: Balance) -> Band:
    if score < balance.rapport_low:
        return "low"
    return "high" if score >= balance.rapport_high else "neutral"


def silence(
    p: Progression | None, level: int | None, turns: Sequence[GuestTurn], end_ns: int
) -> int:
    """What the guest's long waits cost the conversation at the player's `level` (T033C,
    D050, D057): nothing at a band whose `silence_cost` is 0 (beginner levels). Otherwise each
    wait runs from the guest's line to the player's first keystroke (or reply, the guest
    letting it go for a question, or the visit's `end_ns`), busy hands or not; each past the
    band's `silence_after_s` costs its `silence_cost`, all at most `silence_cost_max`."""
    if p is None or level is None:
        return 0
    b = level_band(p, level)
    after, cost = getattr(p.silence_after_s, b), getattr(p.silence_cost, b)
    if not cost:
        return 0
    ends = ((t.started_ns or t.answered_ns or t.ended_ns or end_ns, t.said_ns) for t in turns)
    long = sum(1 for end, said in ends if end - said > after * NS_PER_S)
    return min(long * cost, getattr(p.silence_cost_max, b))


def less_silence(rapport: Rapport, points: int, balance: Balance) -> Rapport:
    """A judged conversation's score less what its silences cost, and its band again; one not
    judged is left as it is (D057: silence counts only when judged)."""
    if rapport.score is None or not points:
        return rapport
    score = max(rapport.score - points, 0)
    return replace(rapport, score=score, band=band_of(score, balance))
