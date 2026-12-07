"""The game's side of the dialogue contract (T024; D036): the request built from the visit,
the transport that posts it from a background job, and the check of the answer before the
game may use it. No pygame. `transport` takes the function that posts: the in-process mock
backend (ai/mock.py) or HTTPS to the Render backend (`https_post`, T025), chosen by
`provider_for` from the settings:

- BAR_CADENZA_AI_MODE: `offline` (default: the guests' scripts, no contract), `mock` (the
  contract and the mock backend in-process) or `live` (the backend at BAR_CADENZA_AI_URL).
- BAR_CADENZA_AI_URL: the backend's base URL, https (http only for this computer).
- BAR_CADENZA_AI_TOKEN: the developer's token (DEV_TOKEN on the backend). Without it, the
  playtest code pasted in the main menu (T026), kept in Windows Credential Manager
  (`saved_code`). Neither is ever logged or saved in a save.

Failures (T026, D038): `reason` names why a reply failed, for its notice. A LASTING one turns
live dialogue off for the session; a FINAL one would fail again, so the script answers; the
rest offer the player a Retry, which sends the very same request: the backend gives back a
reply it already made (backend/app/main.py `Ledger`). Nothing is ever sent again on its own.

Memory (T027): after a visit the AI answered in, `build_summary` makes the guest's summary
request from the saved visits and memory, `backend_post` sends it where dialogue goes, and
`accept_summary` checks the answer before the save applies it.

Rapport (T029): `build_rapport` makes the request judging a finished visit's conversation, and
`accept_rapport` checks the answer; the game scores it (systems/rapport.py). Since T030 the game
sends it after each visit the AI answered in (`backend_post` with RAPPORT_PATH).
"""

import http.client
import logging
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable, Collection, Mapping, Sequence

from bar_cadenza.ai.dialogue import (
    MAX_ASKED_BEFORE,
    MAX_MEMORIES,
    MAX_MEMORY,
    MAX_SUMMARY,
    MAX_TURN,
    RECENT_TURNS,
    AIError,
    Cue,
    DialogueReply,
    DialogueRequest,
    DialogueResponse,
    DrinkSnapshot,
    ErrorCode,
    ErrorResponse,
    Remembered,
    Turn,
    check_reply,
    parse,
)
from bar_cadenza.ai.jobs import Provider
from bar_cadenza.ai.memory import (
    MAX_ITEM,
    MAX_LINE_BYTES,
    MAX_LINES,
    MAX_NOTES,
    Note,
    SummaryLine,
    SummaryReply,
    SummaryRequest,
    SummaryResponse,
    check_summary,
    mock_summaries,
)
from bar_cadenza.ai.mock import mock_backend
from bar_cadenza.ai.rapport import (
    RapportLine,
    RapportReply,
    RapportRequest,
    RapportResponse,
    check_rapport,
    mock_rapports,
)
from bar_cadenza.ai.server import ask_options
from bar_cadenza.domain.catalogue import Catalogue
from bar_cadenza.domain.encounter import VisitRecord
from bar_cadenza.domain.memory import MemoryItem, line_id, remember
from bar_cadenza.domain.session import Language
from bar_cadenza.persistence.saves import CONTENT_VERSION
from bar_cadenza.systems.visit import Visit

Post = Callable[[bytes], tuple[int, bytes]]  # request body -> (HTTP status, response body)
ECHOED = ("request_id", "save_id", "branch_id", "encounter_id", "base_revision", "content_version")
MAX_ANSWER = 64 * 1024  # bytes read from an answer
# A free Render service asleep takes about a minute to wake (docs/RENDER_SETUP.md); a reply
# later than this is dropped and the script answers (jobs.JobRunner timeout).
LIVE_TIMEOUT_S = 90.0
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
READY_POLL_S = 5.0  # between readiness checks while the service wakes
KEYRING = ("Bar Cadenza", "playtest code")  # Windows Credential Manager: service, user name
LASTING = {  # live dialogue off for the session
    ErrorCode.UNAUTHORIZED,
    ErrorCode.BUDGET_EXHAUSTED,
    ErrorCode.CONTENT_VERSION_MISMATCH,
}
FINAL = {ErrorCode.INVALID_CONTEXT}  # the same request fails again: the script answers
SUMMARY_PATH = "/v1/memory/summarize"
RAPPORT_PATH = "/v1/evaluate"
SUMMARY_ECHOED = ("request_id", "save_id", "character_id", "encounter_id", "content_version")
log = logging.getLogger(__name__)


def build_request(
    visit: Visit,
    now_ns: int,
    save_id: str,
    content_version: int = CONTENT_VERSION,
    memory: tuple[str, Sequence[MemoryItem]] = ("", ()),
    cue: Cue = "reply",
) -> DialogueRequest:
    """The visit as the backend may see it, bounded: the last RECENT_TURNS lines, each cut to
    MAX_TURN characters; what has been told, in earlier visits too; the guest's `memory` of
    them (T028: the summary and the newest MAX_MEMORIES current items, told facts aside, since
    those go as facts); the recipes that can be made; the drink; with `cue`, the line the game
    calls for (T033C). It reads the visit and changes nothing. Scores and money are never in
    it."""
    summary, items = memory
    remembered = [
        Remembered(
            kind=i.kind, speaker=i.speaker, text=i.text[:MAX_MEMORY],
            confirmed=i.status == "confirmed",
        )
        for i in items
        if i.status != "superseded" and i.kind != "fact"
    ][-MAX_MEMORIES:]  # fmt: skip
    drink = visit.drink
    if visit.served:
        stage = "served"
    else:
        stage = "in_progress" if drink else "not_started"
    poured = drink.additions if drink else {}
    makeable = set(visit.makeable)  # in stock (T031); a named order is listed all the same
    offered = [r for r in visit.available if r in makeable or r == visit.order.recipe_id]
    greeting = cue == "greeting"  # the guest coming in: no lines yet, the order theirs to make
    lines = () if greeting else visit.lines[-RECENT_TURNS:]
    return DialogueRequest(
        request_id=uuid.uuid4().hex,
        save_id=save_id,
        encounter_id=visit.encounter.encounter_id,
        character_id=visit.guest.character_id,
        base_revision=visit.encounter.revision,
        language=visit.language,
        content_version=content_version,
        recent_turns=tuple(
            Turn(
                speaker="bartender" if line.speaker == "you" else "guest", text=line.text[:MAX_TURN]
            )
            for line in lines
        ),
        memory_summary=summary[:MAX_SUMMARY],
        memories=tuple(remembered),
        visit_id=visit.script.visit_id,
        visit_number=visit.meeting,
        stage=visit.stage,
        told_facts=(*visit.known, *visit.facts),
        told_tastes=visit.order.revealed,
        order_recipe_id=None if greeting else visit.order.recipe_id,
        available_recipe_ids=tuple(offered),
        drink=DrinkSnapshot(
            stage=stage,
            poured_ml={i: round(ul / 1000) for i, ul in poured.items()},
            outcome=visit.outcome,
            share_left=visit.drink_left(now_ns),
        ),
        phase=visit.encounter.phase,
        bartender_busy=visit.busy,
        can_ask=True,  # this game takes the guest's requests (T033B)
        asked=() if greeting else visit.order.adjustments,
        cue=cue,
        last_recipe_id=visit.last_recipe_id if greeting else None,
        asked_before=tuple(q[:MAX_TURN] for q in visit.asked_before[-MAX_ASKED_BEFORE:]),
    )


def transport(post: Post) -> Provider:
    """A `jobs.Provider` posting the job's `DialogueRequest`; the answer comes back raw for
    `accept` on the main thread."""
    return lambda job, cancel: post(job.payload.model_dump_json().encode())


def accept(
    answer: tuple[int, bytes], request: DialogueRequest, catalogue: Catalogue
) -> DialogueReply:
    """The reply in `answer`, if it answers `request` and keeps to the contract; else AIError
    with the backend's code, or INVALID_RESPONSE. Checked again here: a recipe must be one the
    bartender can make, a fact the guest's and not told yet, a request one offered (T033B)."""
    response = parse(DialogueResponse, _body(answer), ErrorCode.INVALID_RESPONSE)
    for name in ECHOED:
        if getattr(response, name) != getattr(request, name):
            raise AIError(ErrorCode.INVALID_RESPONSE, f"{name} does not match the request")
    told = set(request.told_facts)
    facts = {f: f in told for f in catalogue.characters[request.character_id].facts}
    offered = [o.request for o in ask_options(catalogue, request)]
    check_reply(response.reply, request.language, request.available_recipe_ids, facts, offered)
    return response.reply


def _body(answer: tuple[int, bytes]) -> bytes:
    """The body of a 200 answer; else AIError with the backend's code, or INVALID_RESPONSE."""
    status, body = answer
    if status != 200:
        code = ErrorCode.INVALID_RESPONSE
        try:
            code = ErrorResponse.model_validate_json(body, strict=True).error
        except ValueError:
            pass
        raise AIError(code, f"HTTP {status}")
    return body


def build_summary(
    visit: VisitRecord,
    visits: list[VisitRecord],
    summaries: dict[str, str],
    stored: list[MemoryItem],
    catalogue: Catalogue,
    language: Language,
    save_id: str,
    content_version: int = CONTENT_VERSION,
) -> SummaryRequest:
    """The summary request for a finished visit: its newest lines (bounded) with their IDs, the
    guest's summary so far, the items the guest remembers from earlier visits (the newest,
    current ones) and every fact the guest has told up to this visit."""
    cid, eid = visit.character_id, visit.encounter_id
    upto = visits[: next((i for i, v in enumerate(visits) if v.encounter_id == eid), len(visits))]
    earlier = remember(cid, upto, stored, catalogue, language)
    notes = [
        Note(item_id=i.item_id, kind=i.kind, speaker=i.speaker, text=i.text[:MAX_ITEM])
        for i in earlier
        if i.status != "superseded"
    ][-MAX_NOTES:]
    lines, size = [], 0
    for index in range(len(visit.lines) - 1, max(len(visit.lines) - MAX_LINES, 0) - 1, -1):
        line = visit.lines[index]
        text = line.text[:MAX_TURN]
        if (size := size + len(text.encode())) > MAX_LINE_BYTES:
            break
        speaker = "bartender" if line.speaker == "you" else "guest"
        lines.append(SummaryLine(line_id=line_id(eid, index), speaker=speaker, text=text))
    told = dict.fromkeys(f for v in (*upto, visit) if v.character_id == cid for f in v.facts)
    return SummaryRequest(
        request_id=uuid.uuid4().hex,
        save_id=save_id,
        character_id=cid,
        encounter_id=eid,
        language=language,
        content_version=content_version,
        previous_summary=summaries.get(cid, ""),
        notes=tuple(notes),
        lines=tuple(reversed(lines)),
        told_facts=tuple(f for f in told if f in catalogue.characters[cid].facts),
    )


def accept_summary(answer: tuple[int, bytes], request: SummaryRequest) -> SummaryReply:
    """The summary in `answer`, if it answers `request` and keeps to the contract
    (`check_summary`); else AIError."""
    return _accept(SummaryResponse, check_summary, answer, request)


def accept_rapport(answer: tuple[int, bytes], request: RapportRequest) -> RapportReply:
    """The same for a judged conversation (`check_rapport`)."""
    return _accept(RapportResponse, check_rapport, answer, request)


def _accept(response_type, check, answer: tuple[int, bytes], request):
    response = parse(response_type, _body(answer), ErrorCode.INVALID_RESPONSE)
    for name in SUMMARY_ECHOED:
        if getattr(response, name) != getattr(request, name):
            raise AIError(ErrorCode.INVALID_RESPONSE, f"{name} does not match the request")
    check(response.reply, request)
    return response.reply


def build_rapport(
    visit: VisitRecord,
    busy_lines: Collection[int],
    visits: list[VisitRecord],
    summaries: dict[str, str],
    stored: list[MemoryItem],
    catalogue: Catalogue,
    language: Language,
    save_id: str,
) -> RapportRequest:
    """The request judging a finished visit's conversation: what its summary is made from
    (`build_summary`), with the player's lines said while making the drink marked
    (`Visit.busy_lines`). No time, score or money is in it."""
    summary = build_summary(visit, visits, summaries, stored, catalogue, language, save_id)
    busy = {line_id(visit.encounter_id, index) for index in busy_lines}
    lines = tuple(RapportLine(**dict(i), busy=i.line_id in busy) for i in summary.lines)
    return RapportRequest(**{**dict(summary), "lines": lines})


def summary_items(reply: SummaryReply, request: SummaryRequest) -> list[MemoryItem]:
    """A checked summary's new memories as items: confirmed if said outright, else an
    inference."""
    eid = request.encounter_id
    return [
        MemoryItem(
            f"{eid}:ai:{n}", request.character_id, eid, m.kind, m.speaker, m.text, m.evidence,
            "confirmed" if m.confirmed else "inference", m.supersedes,
        )
        for n, m in enumerate(reply.memories)
    ]  # fmt: skip


def https_post(
    url: str, token: str, timeout_s: float = LIVE_TIMEOUT_S, path: str = "/v1/dialogue"
) -> Post:
    """A `Post` to the backend's route at `path`. An error status comes back as an answer
    (for `accept`); a connection failure or timeout raises, and the job reports it."""

    def post(body: bytes) -> tuple[int, bytes]:
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {token}"}
        request = urllib.request.Request(f"{url}{path}", body, headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=timeout_s) as answer:
                return answer.status, answer.read(MAX_ANSWER)
        except urllib.error.HTTPError as error:
            with error:
                return error.code, error.read(MAX_ANSWER)

    return post


def reason(error: str) -> str:
    """Why a reply failed, from a job's error or the backend's code: an ErrorCode's value,
    "timeout" (the runner's or the socket's), "busy" (the runner full) or "network" (anything
    else: no connection, a broken answer)."""
    name = error.split(":")[0].replace("TimeoutError", "timeout")
    return name if name in ErrorCode.__members__ or name in ("timeout", "busy") else "network"


def _status(url: str, token: str | None = None, timeout_s: float = LIVE_TIMEOUT_S) -> int | None:
    """The HTTP status of a GET, or None when nothing answers."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=timeout_s) as answer:
            return answer.status
    except urllib.error.HTTPError as error:
        error.close()
        return error.code
    except OSError, http.client.HTTPException:
        return None


def wake(url: str, report: Callable[[str], None]) -> None:
    """Check in the background whether the backend is ready, so a sleeping service starts
    waking while the player is in the menus: `report` gets "connecting", then "ready", or
    "unreachable" if it is not within LIVE_TIMEOUT_S. Only the free GET /readyz."""

    def check() -> None:
        report("connecting")
        end = time.monotonic() + LIVE_TIMEOUT_S
        while (left := end - time.monotonic()) > 0:
            if _status(f"{url}/readyz", timeout_s=left) == 200:
                report("ready")
                return
            time.sleep(min(READY_POLL_S, max(end - time.monotonic(), 0)))
        report("unreachable")

    threading.Thread(target=check, name="ai-wake", daemon=True).start()


def check_code(url: str, code: str) -> str:
    """Whether the backend takes this playtest code: "ok", "rejected" or "unreachable".
    Blocks: call it off the main thread."""
    status = _status(f"{url}/v1/auth", code.strip())
    return "ok" if status == 200 else "rejected" if status == 401 else "unreachable"


def saved_code() -> str | None:
    """The playtest code saved on this computer, if any (never in a save, a log or the
    build)."""
    try:
        import keyring  # here: the backend shares this module and has no keyring

        return keyring.get_password(*KEYRING)
    except Exception as exc:  # no usable credential store: as if none were saved
        log.warning("cannot read the saved playtest code (%s)", type(exc).__name__)
        return None


def save_code(code: str) -> bool:
    """Keep the playtest code in Windows Credential Manager; False if it cannot."""
    try:
        import keyring

        keyring.set_password(*KEYRING, code.strip())
        return True
    except Exception as exc:
        log.warning("cannot save the playtest code (%s)", type(exc).__name__)
        return False


def live_url(env: Mapping[str, str]) -> str | None:
    """The backend's URL when live dialogue is asked for and a credential may go there:
    https, or http for this computer only."""
    if env.get("BAR_CADENZA_AI_MODE", "offline").strip().lower() != "live":
        return None
    url = env.get("BAR_CADENZA_AI_URL", "").strip().rstrip("/")
    parts = urllib.parse.urlsplit(url)
    secure = parts.scheme == "https" or parts.scheme == "http" and parts.hostname in LOCAL_HOSTS
    return url if secure and parts.hostname else None


def provider_for(
    env: Mapping[str, str],
    catalogue: Catalogue,
    report: Callable[[str], None] = lambda state: None,
) -> tuple[Provider | None, str | None]:
    """The dialogue provider BAR_CADENZA_AI_MODE asks for, and a notice (locale key) when it
    cannot be used: None and no notice offline; None and "ai.not_configured" for live
    dialogue without a usable URL (or an unknown mode), "ai.no_code" without a token or a
    saved playtest code, so the guests speak from their scripts. Live, it also starts
    checking the backend (`wake`, telling `report`)."""
    mode = env.get("BAR_CADENZA_AI_MODE", "offline").strip().lower()
    if mode == "mock":
        return transport(mock_backend(catalogue)), None
    if mode != "live":
        return None, None if mode == "offline" else "ai.not_configured"
    if (url := live_url(env)) is None:
        return None, "ai.not_configured"
    if not (credential := env.get("BAR_CADENZA_AI_TOKEN", "").strip() or saved_code()):
        return None, "ai.no_code"
    wake(url, report)
    return transport(https_post(url, credential)), None


def backend_post(env: Mapping[str, str], catalogue: Catalogue, path: str) -> Post | None:
    """Where summaries (T027, SUMMARY_PATH) and judgements (T030, RAPPORT_PATH) go: like
    dialogue, the mock in-process or the live backend; None offline, or live without a usable
    URL or credential."""
    if env.get("BAR_CADENZA_AI_MODE", "offline").strip().lower() == "mock":
        return {SUMMARY_PATH: mock_summaries, RAPPORT_PATH: mock_rapports}[path](catalogue)
    url, credential = live_url(env), env.get("BAR_CADENZA_AI_TOKEN", "").strip() or saved_code()
    return https_post(url, credential, path=path) if url and credential else None
