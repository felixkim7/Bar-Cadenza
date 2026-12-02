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
"""

import http.client
import logging
import threading
import time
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
READY_POLL_S = 5.0  # between readiness checks while the service wakes
KEYRING = ("Bar Cadenza", "playtest code")  # Windows Credential Manager: service, user name
LASTING = {  # live dialogue off for the session
    ErrorCode.UNAUTHORIZED,
    ErrorCode.BUDGET_EXHAUSTED,
    ErrorCode.CONTENT_VERSION_MISMATCH,
}
FINAL = {ErrorCode.INVALID_CONTEXT}  # the same request fails again: the script answers
log = logging.getLogger(__name__)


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
