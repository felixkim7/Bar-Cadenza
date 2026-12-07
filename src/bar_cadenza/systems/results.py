"""A finished visit's result (T030, D044): the drink's evaluation (T019) and the conversation's
rapport (T029), written once per encounter with the visit (persistence/saves.py). No pygame.

The conversation is `pending` while it is being judged, and its rapport's `why` then holds a
failure so far. A judgement makes it final; leaving the results screen, or loading the save
again, settles a pending one as not judged (`settled`), so it is final once and its tip is
paid once (T031). The model's words never set a number: the score is the game's (assess).
The bill (T031, systems/economy.py): what the guest paid and what the stock the visit used
was worth, of that what was wasted; the tip follows from the sale, the band and the drink.
"""

import json
from dataclasses import dataclass, replace

from bar_cadenza.ai.rapport import PROMPT_VERSION, RapportReply
from bar_cadenza.domain.catalogue import Balance, Progression
from bar_cadenza.domain.encounter import Outcome
from bar_cadenza.persistence.saves import ResultRow
from bar_cadenza.systems import economy, progression
from bar_cadenza.systems.evaluation import Evaluation, Finding
from bar_cadenza.systems.rapport import Rapport, not_judged


@dataclass(frozen=True)
class Result:
    encounter_id: str
    drink: Evaluation | None  # None: nothing served
    rapport: Rapport
    pending: bool = False  # being judged
    sale: int = 0  # cents (T031)
    used: int = 0  # cents of stock, waste included
    wasted: int = 0
    silence: int = 0  # points the long waits cost the score once judged (T033C, D057)

    def tip(self, balance: Balance) -> int | None:
        """Cents; None while being judged."""
        if self.pending:
            return None
        pleased = self.drink is not None and self.drink.outcome is Outcome.PLEASED
        return economy.tip(balance, self.sale, self.rapport.band, pleased)

    def xp(self, p: Progression) -> int | None:
        """The XP it earns (T032); None while being judged."""
        if self.pending:
            return None
        outcome = self.drink.outcome if self.drink is not None else Outcome.NOT_SERVED
        return progression.visit_xp(p, outcome, self.rapport.band)


def settled(result: Result) -> Result:
    """Final: a conversation still being judged is not judged, with its failure or 'late'."""
    if not result.pending:
        return result
    return replace(result, rapport=not_judged(result.rapport.why or "late"), pending=False)


def to_row(result: Result) -> ResultRow:
    drink, rapport = result.drink, result.rapport
    findings = (
        [[f.part, f.kind, f.points, f.values, f.events] for f in drink.findings] if drink else []
    )
    reply = rapport.reply
    return ResultRow(
        result.encounter_id,
        drink.craft if drink else None,
        drink.fit if drink else None,
        json.dumps(findings, ensure_ascii=False),
        result.pending,
        rapport.score,
        rapport.band,
        rapport.why,
        reply.model_dump_json() if reply else None,
        PROMPT_VERSION if reply else None,
        result.sale,
        result.used,
        result.wasted,
        silence=result.silence,
    )


def from_row(row: ResultRow, outcome: Outcome) -> Result:
    """The stored result; ValueError or TypeError if it does not parse."""
    drink = None
    if row.craft is not None:
        findings = tuple(
            Finding(
                part, kind, points,
                {k: tuple(v) if isinstance(v, list) else v for k, v in values.items()},
                tuple(events),
            )
            for part, kind, points, values, events in json.loads(row.findings)
        )  # fmt: skip
        drink = Evaluation(row.craft, row.fit, outcome, findings)
    reply = RapportReply.model_validate_json(row.judgement) if row.judgement else None
    rapport = Rapport(row.score, row.band, row.why, reply)
    return Result(
        row.encounter_id, drink, rapport, row.pending, row.sale, row.used, row.wasted,
        row.silence,
    )  # fmt: skip
