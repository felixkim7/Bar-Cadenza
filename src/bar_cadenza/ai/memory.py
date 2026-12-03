"""The summary contract (T027; D036, docs/RENDER_RAG_HANDOFF.md section 6), shared by the game
and the backend, with the backend's handling (`handle_summary`) and a deterministic mock. No
pygame, no network, no provider SDK.

After a live (or mock) visit the game sends POST /v1/memory/summarize: the visit's lines with
their IDs, the guest's summary so far, the items the guest remembers (so a correction can
name one) and the facts the guest has told. Only told facts reach the model, by their
canonical text, so a summary cannot leak a fact the journal hides. The reply is a short
summary and at most MAX_NEW items, each resting on lines of this visit; an item the model
only reads into the talk is marked unconfirmed (an inference). Both sides check the reply
(`check_summary`); the backend stores nothing.
"""

from collections.abc import Callable
from functools import partial
from typing import Literal, NamedTuple

from pydantic import Field

from bar_cadenza.ai.dialogue import (
    CONTRACT_VERSION,
    HANGUL,
    MAX_TURN,
    AIError,
    ErrorCode,
    ErrorResponse,
    GuestFact,
    Hex32,
    parse,
)
from bar_cadenza.ai.server import MAX_BODY, STATUS
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.catalogue import ID, Catalogue, Record, Text
from bar_cadenza.domain.session import Language
from bar_cadenza.persistence.saves import CONTENT_VERSION

PROMPT_VERSION = "memory_update_v1"  # prompts/<version>.txt
MAX_SUMMARY_TEXT = 500  # characters of a guest's summary
MAX_NEW = 6  # items one summary may add
MAX_ITEM = 160  # characters of an item
MAX_NOTES = 20  # remembered items sent, the newest
MAX_LINES = 120  # lines of the visit sent, the newest
MAX_LINE_BYTES = 16_000  # their text in all, so the prompt stays within its bound
MAX_EVIDENCE = 4
NewKind = Literal["said", "preference", "promise", "topic"]


class Note(Record):
    """An item the guest remembers, as the model sees it."""

    item_id: Text = Field(max_length=200)
    kind: Text = Field(max_length=20)
    speaker: Text = Field(max_length=20)
    text: Text = Field(max_length=MAX_TURN)


class SummaryLine(Record):
    line_id: Text = Field(max_length=200)
    speaker: Literal["bartender", "guest"]
    text: Text = Field(max_length=MAX_TURN)


class SummaryRequest(Record):
    contract_version: Literal[1] = CONTRACT_VERSION
    request_id: Hex32
    save_id: Hex32
    character_id: ID
    encounter_id: Text = Field(max_length=100)  # the visit summarized
    language: Language
    content_version: int = Field(ge=1)
    previous_summary: str = Field(default="", max_length=MAX_SUMMARY_TEXT)
    notes: tuple[Note, ...] = Field(default=(), max_length=MAX_NOTES)
    lines: tuple[SummaryLine, ...] = Field(max_length=MAX_LINES)
    told_facts: tuple[ID, ...] = Field(default=(), max_length=200)


class SummaryContext(Record):
    """What the model gets: the request's data, the told facts by their canonical text."""

    language: Language
    guest_name: str
    told_facts: tuple[GuestFact, ...]
    previous_summary: str
    notes: tuple[Note, ...]
    lines: tuple[SummaryLine, ...]


class NewMemory(Record):
    kind: NewKind
    speaker: Literal["guest", "bartender"]  # who said it; the bartender's claims stay theirs
    text: Text = Field(max_length=MAX_ITEM)
    evidence: tuple[Text, ...] = Field(min_length=1, max_length=MAX_EVIDENCE)  # line IDs
    confirmed: bool  # said outright on those lines; False: the model's reading (an inference)
    supersedes: Text | None = None  # a note this corrects


class SummaryReply(Record):
    summary: Text = Field(min_length=1, max_length=MAX_SUMMARY_TEXT)
    memories: tuple[NewMemory, ...] = Field(default=(), max_length=MAX_NEW)


class SummaryResponse(Record):
    contract_version: Literal[1] = CONTRACT_VERSION
    request_id: Hex32
    save_id: Hex32
    character_id: ID
    encounter_id: Text
    content_version: int
    prompt_version: Text
    mode: Literal["live", "mock"]
    reply: SummaryReply


def check_summary(reply: SummaryReply, request: SummaryRequest) -> None:
    """Raise INVALID_RESPONSE unless the summary and every item are in the save's language,
    every item rests on lines sent, and a correction names a note sent."""

    def bad(detail: str) -> AIError:
        return AIError(ErrorCode.INVALID_RESPONSE, detail)

    lines = {line.line_id for line in request.lines}
    notes = {note.item_id for note in request.notes}
    for text in (reply.summary, *(m.text for m in reply.memories)):
        if not text.strip() or (HANGUL.search(text) is None) == (request.language == "ko"):
            raise bad(f"a text is not in {request.language!r}")
    for memory in reply.memories:
        if not set(memory.evidence) <= lines:
            raise bad("evidence names a line not sent")
        if memory.supersedes is not None and memory.supersedes not in notes:
            raise bad("a correction names an item not sent")


def assemble_summary(request: SummaryRequest, catalogue: Catalogue) -> SummaryContext:
    """The model's context, after checking the request against canonical content: a known
    guest, their own facts, the visit's own lines."""
    guest = catalogue.characters.get(request.character_id)
    if guest is None:
        raise AIError(ErrorCode.INVALID_CONTEXT, "unknown guest")
    if not set(request.told_facts) <= set(guest.facts):
        raise AIError(ErrorCode.INVALID_CONTEXT, "a fact that is not the guest's")
    ids = [line.line_id for line in request.lines]
    prefix = f"{request.encounter_id}#"
    if len(set(ids)) != len(ids) or not all(i.startswith(prefix) for i in ids):
        raise AIError(ErrorCode.INVALID_CONTEXT, "lines from another visit, or repeated")
    lang = request.language
    return SummaryContext(
        language=lang,
        guest_name=getattr(guest.name, lang),
        told_facts=tuple(
            GuestFact(fact_id=f, text=getattr(guest.facts[f].text, lang), told=True)
            for f in request.told_facts
        ),
        previous_summary=request.previous_summary,
        notes=request.notes,
        lines=request.lines,
    )


def render_summary(context: SummaryContext) -> tuple[str, str]:
    """The trusted instructions (a fixed, versioned file) and the context as JSON data."""
    instructions = (resource_root() / f"prompts/{PROMPT_VERSION}.txt").read_text(encoding="utf-8")
    return instructions, context.model_dump_json()


class Call(NamedTuple):
    """A call about a finished visit: the summary here, the rapport in ai/rapport.py."""

    request: type[Record]
    assemble: Callable  # (request, catalogue) -> what the model gets; AIError if it may not
    reply: type[Record]
    check: Callable  # (reply, request); AIError if it may not be used
    response: type[Record]
    prompt_version: str


SUMMARY = Call(
    SummaryRequest, assemble_summary, SummaryReply, check_summary, SummaryResponse, PROMPT_VERSION
)


def handle_call(
    call: Call, body: bytes, catalogue: Catalogue, content_version: int, generate, mode: str
) -> tuple[int, bytes]:
    """The backend's answer to `call`: (HTTP status, JSON body). `generate(request, context)`
    gives the model's reply as JSON text. Errors carry a code only."""
    request_id = None
    try:
        if len(body) > MAX_BODY:
            raise AIError(ErrorCode.INVALID_CONTEXT, f"over {MAX_BODY} bytes")
        request = parse(call.request, body, ErrorCode.INVALID_CONTEXT)
        request_id = request.request_id
        if request.content_version != content_version:
            raise AIError(ErrorCode.CONTENT_VERSION_MISMATCH)
        context = call.assemble(request, catalogue)
        try:
            raw = generate(request, context)
        except AIError:
            raise
        except Exception as exc:  # a provider failure is a code, never a result
            raise AIError(ErrorCode.PROVIDER_UNAVAILABLE, type(exc).__name__) from None
        reply = parse(call.reply, raw, ErrorCode.INVALID_RESPONSE)
        call.check(reply, request)
    except AIError as error:
        answer = ErrorResponse(error=error.code, request_id=request_id)
        return STATUS[error.code], answer.model_dump_json().encode()
    response = call.response(
        request_id=request.request_id,
        save_id=request.save_id,
        character_id=request.character_id,
        encounter_id=request.encounter_id,
        content_version=request.content_version,
        prompt_version=call.prompt_version,
        mode=mode,
        reply=reply,
    )
    return 200, response.model_dump_json().encode()


handle_summary = partial(handle_call, SUMMARY)  # POST /v1/memory/summarize


def mock_summary(request: SummaryRequest, context: SummaryContext) -> SummaryReply:
    """A deterministic summary: the facts told and the guest's last line, said outright."""
    told = "; ".join(f.text for f in context.told_facts)
    if context.language == "ko":
        summary = f"{context.guest_name} 씨가 바에 다녀갔다." + (
            f" 알게 된 것: {told}" if told else ""
        )
    else:
        summary = f"{context.guest_name} visited the bar." + (f" Learned: {told}" if told else "")
    guest = [line for line in context.lines if line.speaker == "guest"]
    memories = (
        (
            NewMemory(
                kind="said",
                speaker="guest",
                text=guest[-1].text[:MAX_ITEM],
                evidence=(guest[-1].line_id,),
                confirmed=True,
            ),
        )
        if guest
        else ()
    )
    return SummaryReply(summary=summary[:MAX_SUMMARY_TEXT], memories=memories)


def mock_call(call: Call, mock: Callable, catalogue: Catalogue, content_version: int):
    """A `client.Post`: `call`'s route, in-process, answered by `mock(request, context)`."""

    def generate(request, context) -> str:
        return mock(request, context).model_dump_json()

    def post(body: bytes) -> tuple[int, bytes]:
        return handle_call(call, body, catalogue, content_version, generate, "mock")

    return post


def mock_summaries(catalogue: Catalogue, content_version: int = CONTENT_VERSION):
    """A `client.Post`: the backend's summary route, in-process, with `mock_summary`."""
    return mock_call(SUMMARY, mock_summary, catalogue, content_version)
