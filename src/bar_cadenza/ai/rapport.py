"""The rapport contract (T029; D036, D044; SCORING), shared by the game and the backend: POST
/v1/evaluate judges a finished visit's conversation, apart from the guest's own dialogue. No
pygame, no network, no provider SDK.

The model gets what the visit's summary is made from (ai/memory.py), with the bartender's lines
said while making the drink marked `busy`; no times, drink scores or money, so a late reply
cannot be judged at all. For each dimension it gives a level (0 to MAX_LEVEL), the bartender's
lines it rests on and a short note, or null without evidence: what the bartender did not say
is never evidence. Both sides check the reply (`check_rapport`). The score is the game's
(systems/rapport.py); the reply has no field for one, nor for money or XP.
"""

from functools import partial

from pydantic import Field

from bar_cadenza.ai.dialogue import HANGUL, AIError, ErrorCode
from bar_cadenza.ai.memory import (
    MAX_EVIDENCE,
    MAX_LINES,
    Call,
    SummaryContext,
    SummaryLine,
    SummaryRequest,
    SummaryResponse,
    assemble_summary,
    handle_call,
    mock_call,
)
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.catalogue import Catalogue, Record, Text
from bar_cadenza.persistence.saves import CONTENT_VERSION

PROMPT_VERSION = "rapport_evaluation_v1"  # prompts/<version>.txt, the rubric's version too
MAX_LEVEL = 4  # 2 is ordinary courtesy
MAX_NOTE = 120  # characters


class RapportLine(SummaryLine):
    busy: bool = False  # the bartender's: said while making the drink


class RapportRequest(SummaryRequest):
    lines: tuple[RapportLine, ...] = Field(max_length=MAX_LINES)


class RapportContext(SummaryContext):
    lines: tuple[RapportLine, ...]


class Judged(Record):
    evidence: tuple[Text, ...] = Field(min_length=1, max_length=MAX_EVIDENCE)  # bartender's lines
    note: Text = Field(max_length=MAX_NOTE)  # why, in the save's language
    level: int = Field(ge=0, le=MAX_LEVEL)


class RapportReply(Record):
    """Each dimension of the rubric; None: nothing the bartender said shows it."""

    attention: Judged | None
    relevance: Judged | None
    boundaries: Judged | None
    continuity: Judged | None
    respect: Judged | None


DIMENSIONS = tuple(RapportReply.model_fields)


class RapportResponse(SummaryResponse):
    reply: RapportReply


def bartender_lines(request: RapportRequest) -> list[str]:
    """The line IDs a judgement may rest on."""
    return [line.line_id for line in request.lines if line.speaker == "bartender"]


def check_rapport(reply: RapportReply, request: RapportRequest) -> None:
    """Raise INVALID_RESPONSE unless every judgement rests on the bartender's lines sent and
    its note is in the save's language."""
    said = set(bartender_lines(request))
    for name, judged in reply:
        if judged is None:
            continue
        if not set(judged.evidence) <= said:
            raise AIError(ErrorCode.INVALID_RESPONSE, f"{name}: not the bartender's lines")
        korean = HANGUL.search(judged.note) is not None
        if not judged.note.strip() or korean != (request.language == "ko"):
            raise AIError(ErrorCode.INVALID_RESPONSE, f"{name}: not in {request.language!r}")


def assemble_rapport(request: RapportRequest, catalogue: Catalogue) -> RapportContext:
    """The model's context, checked like a summary's; a visit the bartender said nothing in is
    not for judging."""
    if not bartender_lines(request):
        raise AIError(ErrorCode.INVALID_CONTEXT, "the bartender said nothing")
    return RapportContext(**dict(assemble_summary(request, catalogue)))


def render_rapport(context: RapportContext) -> tuple[str, str]:
    """The trusted instructions (a fixed, versioned file) and the context as JSON data."""
    instructions = (resource_root() / f"prompts/{PROMPT_VERSION}.txt").read_text(encoding="utf-8")
    return instructions, context.model_dump_json()


RAPPORT = Call(
    RapportRequest, assemble_rapport, RapportReply, check_rapport, RapportResponse, PROMPT_VERSION
)
handle_rapport = partial(handle_call, RAPPORT)  # POST /v1/evaluate


def mock_rapport(request: RapportRequest, context: RapportContext) -> RapportReply:
    """Deterministic and neutral, whatever was said: it cannot judge. Attention and respect as
    ordinary courtesy, on the bartender's last line."""
    note = "모의 평가입니다." if context.language == "ko" else "A mock assessment."
    plain = Judged(evidence=(bartender_lines(request)[-1],), note=note, level=MAX_LEVEL // 2)
    return RapportReply(
        attention=plain, relevance=None, boundaries=None, continuity=None, respect=plain
    )


def mock_rapports(catalogue: Catalogue, content_version: int = CONTENT_VERSION):
    """A `client.Post`: the backend's evaluation route, in-process, with `mock_rapport`."""
    return mock_call(RAPPORT, mock_rapport, catalogue, content_version)
