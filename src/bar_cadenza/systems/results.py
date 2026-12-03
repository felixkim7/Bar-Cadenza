"""A finished visit's result (T030, D044): the drink's evaluation (T019) and the conversation's
rapport (T029), written once per encounter with the visit (persistence/saves.py). No pygame.

The conversation is `pending` while it is being judged, and its rapport's `why` then holds a
failure so far. A judgement makes it final; leaving the results screen, or loading the save
again, settles a pending one as not judged (`settled`), so it is final once and a tip (T031)
is paid once. The model's words never set a number: the score is the game's (assess).
"""

import json
from dataclasses import dataclass, replace

from bar_cadenza.ai.rapport import PROMPT_VERSION, RapportReply
from bar_cadenza.domain.encounter import Outcome
from bar_cadenza.persistence.saves import ResultRow
from bar_cadenza.systems.evaluation import Evaluation, Finding
from bar_cadenza.systems.rapport import Rapport, not_judged


@dataclass(frozen=True)
class Result:
    encounter_id: str
    drink: Evaluation | None  # None: nothing served
    rapport: Rapport
    pending: bool = False  # being judged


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
    return Result(
        row.encounter_id, drink, Rapport(row.score, row.band, row.why, reply), row.pending
    )
