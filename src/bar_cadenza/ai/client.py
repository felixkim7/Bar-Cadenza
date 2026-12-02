"""The game's side of the dialogue contract (T024; D036): the request built from the visit,
the transport that posts it from a background job, and the check of the answer before the
game may use it. No pygame, no network: `transport` takes the function that posts, which is
the mock backend now (ai/mock.py) and HTTPS to Render with T025.
"""

import uuid
from collections.abc import Callable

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
from bar_cadenza.domain.catalogue import Catalogue
from bar_cadenza.persistence.saves import CONTENT_VERSION
from bar_cadenza.systems.visit import Visit

Post = Callable[[bytes], tuple[int, bytes]]  # request body -> (HTTP status, response body)
ECHOED = ("request_id", "save_id", "branch_id", "encounter_id", "base_revision", "content_version")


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
