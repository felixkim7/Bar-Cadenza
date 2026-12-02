"""The game's side of the dialogue contract (T024; D036): the request built from the visit,
the transport that posts it from a background job, and the check of the answer before the
game may use it. No pygame. `transport` takes the function that posts: the in-process mock
backend (ai/mock.py) or HTTPS to the Render backend (`https_post`, T025), chosen by
`provider_for` from the settings:

- BAR_CADENZA_AI_MODE: `offline` (default: the guests' scripts, no contract), `mock` (the
  contract and the mock backend in-process) or `live` (the backend at BAR_CADENZA_AI_URL).
- BAR_CADENZA_AI_URL: the backend's base URL, https (http only for this computer).
- BAR_CADENZA_AI_TOKEN: the developer token the backend expects (T026 replaces it with
  playtest codes). Never logged, never saved.
"""

import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable, Mapping

from bar_cadenza.ai.dialogue import (
    MAX_TURN,
    RECENT_TURNS,
    AIError,
    DialogueReply,
    DialogueRequest,
    DialogueResponse,
    DrinkSnapshot,
    ErrorCode,
    ErrorResponse,
    Turn,
    check_reply,
    parse,
)
from bar_cadenza.ai.jobs import Provider
from bar_cadenza.ai.mock import mock_backend
from bar_cadenza.domain.catalogue import Catalogue
from bar_cadenza.persistence.saves import CONTENT_VERSION
from bar_cadenza.systems.visit import Visit

Post = Callable[[bytes], tuple[int, bytes]]  # request body -> (HTTP status, response body)
ECHOED = ("request_id", "save_id", "branch_id", "encounter_id", "base_revision", "content_version")
MAX_ANSWER = 64 * 1024  # bytes read from an answer
# A free Render service asleep takes about a minute to wake (docs/RENDER_SETUP.md); a reply
# later than this is dropped and the script answers (jobs.JobRunner timeout).
LIVE_TIMEOUT_S = 90.0
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


def build_request(
    visit: Visit, now_ns: int, save_id: str, content_version: int = CONTENT_VERSION
) -> DialogueRequest:
    """The visit as the backend may see it, bounded: the last RECENT_TURNS lines, each cut to
    MAX_TURN characters; what has been told; the recipes that can be made; the drink. It reads
    the visit and changes nothing. Scores and money are never in it."""
    drink = visit.drink
    if visit.served:
        stage = "served"
    else:
        stage = "in_progress" if drink else "not_started"
    poured = drink.additions if drink else {}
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
            for line in visit.lines[-RECENT_TURNS:]
        ),
        told_facts=tuple(visit.facts),
        told_tastes=visit.order.revealed,
        order_recipe_id=visit.order.recipe_id,
        available_recipe_ids=tuple(visit.available),
        drink=DrinkSnapshot(
            stage=stage,
            poured_ml={i: round(ul / 1000) for i, ul in poured.items()},
            outcome=visit.outcome,
            share_left=visit.drink_left(now_ns),
        ),
        phase=visit.encounter.phase,
        bartender_busy=visit.busy,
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
    bartender can make, a fact the guest's and not told yet."""
    status, body = answer
    if status != 200:
        code = ErrorCode.INVALID_RESPONSE
        try:
            code = ErrorResponse.model_validate_json(body, strict=True).error
        except ValueError:
            pass
        raise AIError(code, f"HTTP {status}")
    response = parse(DialogueResponse, body, ErrorCode.INVALID_RESPONSE)
    for name in ECHOED:
        if getattr(response, name) != getattr(request, name):
            raise AIError(ErrorCode.INVALID_RESPONSE, f"{name} does not match the request")
    told = set(request.told_facts)
    facts = {f: f in told for f in catalogue.characters[request.character_id].facts}
    check_reply(response.reply, request.language, request.available_recipe_ids, facts)
    return response.reply


def https_post(url: str, token: str, timeout_s: float = LIVE_TIMEOUT_S) -> Post:
    """A `Post` to the backend's dialogue route. An error status comes back as an answer (for
    `accept`); a connection failure or timeout raises, and the job reports it."""

    def post(body: bytes) -> tuple[int, bytes]:
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {token}"}
        request = urllib.request.Request(f"{url}/v1/dialogue", body, headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=timeout_s) as answer:
                return answer.status, answer.read(MAX_ANSWER)
        except urllib.error.HTTPError as error:
            with error:
                return error.code, error.read(MAX_ANSWER)

    return post


def wake(url: str) -> None:
    """Ask the backend for its health once, in the background, so a sleeping free service
    starts waking while the player is in the menus. Whatever happens is ignored."""

    def ping() -> None:
        try:
            urllib.request.urlopen(f"{url}/healthz", timeout=LIVE_TIMEOUT_S).close()
        except OSError:
            pass

    threading.Thread(target=ping, name="ai-wake", daemon=True).start()


def provider_for(
    env: Mapping[str, str], catalogue: Catalogue
) -> tuple[Provider | None, str | None]:
    """The dialogue provider BAR_CADENZA_AI_MODE asks for, and a notice (locale key) when it
    cannot be used: None and no notice offline; None and "ai.not_configured" for live
    dialogue without an https URL and a token (or an unknown mode), so the guests speak from
    their scripts. Live, it also starts waking the backend (`wake`)."""
    mode = env.get("BAR_CADENZA_AI_MODE", "offline").strip().lower()
    if mode == "mock":
        return transport(mock_backend(catalogue)), None
    if mode != "live":
        return None, None if mode == "offline" else "ai.not_configured"
    url = env.get("BAR_CADENZA_AI_URL", "").strip().rstrip("/")
    token = env.get("BAR_CADENZA_AI_TOKEN", "").strip()
    parts = urllib.parse.urlsplit(url)
    secure = parts.scheme == "https" or parts.scheme == "http" and parts.hostname in LOCAL_HOSTS
    if not (secure and parts.hostname and token):
        return None, "ai.not_configured"
    wake(url)
    return transport(https_post(url, token)), None
