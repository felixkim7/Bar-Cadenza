"""The dialogue contract (T024; DATA_MODELS "AI request envelope" and "Dialogue response
contract"; D036 and docs/RENDER_RAG_HANDOFF.md sections 5 and 7), shared by the game and the
backend. No pygame, no provider SDK, no network.

- `DialogueRequest`: what the game sends for the guest's next line (POST /v1/dialogue). IDs
  match the answer to its save, branch, encounter and revision; the rest is a bounded local
  snapshot: recent lines, memory summary, what has been told, the recipes the bartender can
  make, the drink. It is player-supplied data: the backend checks it against canonical content
  and never treats its text as instructions.
- `DialogueContext`: what the backend gives the model (ai/server.py `assemble`). Only facts the
  guest may tell now are in it.
- `DialogueReply`: what the model may return; `check_reply` runs on both sides. A score, XP or
  money has no field to travel in. Since T033B (D054) it may carry the guest's `requests` about
  their named drink, only from the `ask_options` offered in code, and only to a game that says
  it takes them (`can_ask`): the released package never receives the field (D043).
- `cue` (T033C, D057): what the guest's line is for: a reply to the bartender (the default,
  all an older game asks), or a line nobody asked for that the game calls for: a question of
  the guest's own in a lull, a nudge, the reaction to the served drink, a remark on a drink
  thrown out; since T033C's round 5 a returning guest's greeting, which orders (a drink
  offered, by `order_proposal`, or none: a recommendation), and a farewell. The reply is the
  same; any other such line is only talk (no order, no request).
- `DialogueResponse` / `ErrorResponse`: the answer on the wire.
"""

import re
from collections.abc import Collection, Mapping
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, ValidationError, model_validator

from bar_cadenza.domain.catalogue import (
    ID,
    MAX_ASKED,
    Adjustment,
    Expression,
    Flavor,
    Preferences,
    Record,
    Text,
)
from bar_cadenza.domain.encounter import Outcome, Phase
from bar_cadenza.domain.session import Language

CONTRACT_VERSION = 1
RECENT_TURNS = 20  # lines of this visit sent (12 until T033C); earlier visits: the memory (T027)
MAX_TURN = 500  # characters of one line
MAX_SUMMARY = 2_000  # characters
MAX_MEMORIES = 12  # remembered items sent with a dialogue request (T028), the newest
MAX_MEMORY = 200  # characters of one
MAX_LISTED = 2_000  # recipe or fact IDs in one request
MAX_UTTERANCE = 600  # characters in one reply
MAX_REVELATIONS = 2  # facts one reply may tell
MAX_OPTIONS = 80  # requests offered to the model about one drink (T033B)
MAX_ASKED_BEFORE = 20  # the guest's questions from earlier visits sent, the newest (T033C)
HANGUL = re.compile(r"[가-힣ㄱ-ㆎ]")  # syllables and compatibility letters
Hex32 = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]  # uuid4().hex: request and save IDs
Cue = Literal[
    "reply", "question", "nudge", "reaction", "discarded", "greeting", "farewell"
]  # T033C


class ErrorCode(StrEnum):
    """Why the backend gave no reply (handoff section 7). The game shows them localized
    (T026), never as the guest's speech."""

    UNAUTHORIZED = "UNAUTHORIZED"
    INVALID_CONTEXT = "INVALID_CONTEXT"
    RATE_LIMITED = "RATE_LIMITED"
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"
    CONTENT_VERSION_MISMATCH = "CONTENT_VERSION_MISMATCH"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    INVALID_RESPONSE = "INVALID_RESPONSE"
    RESULT_UNAVAILABLE = "RESULT_UNAVAILABLE"


class AIError(ValueError):
    def __init__(self, code: ErrorCode, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


# --- shared parts ---
class Turn(Record):
    speaker: Literal["bartender", "guest"]  # no system or developer roles
    text: Text = Field(max_length=MAX_TURN)


class Remembered(Record):
    """Something the guest remembers from an earlier visit (T027, T028): what was said (and by
    whom), a preference, a promise, an open topic, the tastes told or what was served."""

    kind: Text = Field(max_length=20)
    speaker: Literal["guest", "bartender", "game"]
    text: Text = Field(max_length=MAX_MEMORY)
    confirmed: bool  # False: the summary's reading of the talk, an impression


class DrinkSnapshot(Record):
    stage: Literal["not_started", "in_progress", "served"]
    poured_ml: dict[ID, int] = {}  # ingredient ID -> ml that went into the drink
    outcome: Outcome | None = None  # served: how it went, never the scores
    share_left: float = Field(default=1.0, ge=0, le=1)  # served: what is still in the glass


# --- the game to the backend ---
class DialogueRequest(Record):
    contract_version: Literal[1] = CONTRACT_VERSION
    request_id: Hex32
    save_id: Hex32
    branch_id: ID = "main"  # a save's branch; one until saves branch
    encounter_id: Text = Field(max_length=100)
    character_id: ID
    base_revision: int = Field(ge=0)  # the conversation revision the reply answers
    language: Language
    content_version: int = Field(ge=1)
    recent_turns: tuple[Turn, ...] = Field(max_length=RECENT_TURNS)
    memory_summary: str = Field(default="", max_length=MAX_SUMMARY)  # earlier visits (T027)
    memories: tuple[Remembered, ...] = Field(default=(), max_length=MAX_MEMORIES)  # T028
    visit_id: ID | None = None  # the script this visit plays (T028); None: the first visit
    # how many times the guest has come, this visit included (T032); None (a client from
    # before): the script's number
    visit_number: int | None = Field(default=None, ge=1)
    stage: ID | None = None  # the guest's relationship stage (T032); None: an older game
    told_facts: tuple[ID, ...] = Field(default=(), max_length=MAX_LISTED)  # earlier visits too
    told_tastes: Preferences = Preferences()  # what the bartender has learned
    order_recipe_id: ID | None = None  # the recipe the guest named; None: a recommendation
    available_recipe_ids: tuple[ID, ...] = Field(max_length=MAX_LISTED)  # unlocked, in stock
    drink: DrinkSnapshot
    phase: Phase
    bartender_busy: bool = False  # hands busy pouring, shaking or stirring
    # T033B (D054): the game takes the guest's requests about their named drink (an older
    # game does not, and is never sent any); those made so far this visit
    can_ask: bool = False
    asked: tuple[Adjustment, ...] = Field(default=(), max_length=MAX_ASKED)
    cue: Cue = "reply"  # T033C: a line the game calls for; an older game sends none
    last_recipe_id: ID | None = None  # a greeting's: the drink the guest had last visit (T033C)
    # the questions the guest asked the bartender on earlier visits, never asked again (T033C)
    asked_before: tuple[Annotated[Text, Field(max_length=MAX_TURN)], ...] = Field(
        default=(), max_length=MAX_ASKED_BEFORE
    )


# --- the backend to the model ---
class GuestFact(Record):
    fact_id: ID
    text: str
    told: bool  # the bartender has already heard it


class Profile(Record):
    character_id: ID
    name: str
    age_years: int
    appearance: str
    personality: tuple[str, ...]
    voice: str
    tastes: Preferences  # the guest's own (spirits and avoided ingredients as IDs)


class Candidate(Record):
    """A recipe the bartender can make now, chosen in code (server.candidate_recipes)."""

    recipe_id: ID
    name: str
    ingredients: tuple[str, ...]
    flavors: tuple[Flavor, ...]


class AskOption(Record):
    """A change the guest may ask of their named drink (T033B), offered in code
    (systems/requests.py `offered`): the `request` as the reply carries it, and the name of its
    ingredient or garnish in the context's language."""

    request: Adjustment
    name: str | None = None


class Relationship(Record):
    """How well the guest knows the bartender now (T032): the stage and how to talk at it."""

    stage: ID
    manner: str


class DialogueContext(Record):
    contract_version: Literal[1] = CONTRACT_VERSION
    language: Language
    guest: Profile
    facts: tuple[GuestFact, ...]  # only those the guest may tell now, most relevant first
    told_tastes: Preferences
    order: str | None  # the recipe the guest named; None: they asked for a recommendation
    visit_number: int  # the guest's nth visit, this one included (T028)
    relationship: Relationship | None = None  # None: a request from an older game
    # the script it plays (T032: a visit's scripts differ by stage); never sent to the model
    visit_id: ID | None = Field(default=None, exclude=True)
    # the recipe the guest named (`order` is its name); never sent to the model
    order_id: ID | None = Field(default=None, exclude=True)
    memory_summary: str
    memories: tuple[Remembered, ...]
    recent_turns: tuple[Turn, ...]
    candidate_recipes: tuple[Candidate, ...]
    drink: DrinkSnapshot
    allowed_expression_ids: tuple[Expression, ...]
    phase: Phase
    bartender_busy: bool
    # T033B: what the guest may still ask of their named drink (none: nothing to ask, or a
    # game that does not take requests) and what they asked already
    ask_options: tuple[AskOption, ...] = Field(default=(), max_length=MAX_OPTIONS)
    asked: tuple[Adjustment, ...] = ()
    cue: Cue = "reply"  # T033C: what this line is for
    last_drink: str | None = None  # a greeting's: the drink they had last visit, by name
    asked_before: tuple[str, ...] = ()  # the guest's questions from earlier visits


# --- what may come back ---
class OrderProposal(Record):
    recipe_id: ID


class DialogueReply(Record):
    utterance: Text = Field(max_length=MAX_UTTERANCE)
    expression_id: Expression
    intent: Literal["chat", "order", "finish_visit"]
    order_proposal: OrderProposal | None = None
    new_revelations: tuple[ID, ...] = Field(default=(), max_length=MAX_REVELATIONS)
    requests: tuple[Adjustment, ...] = Field(default=(), max_length=MAX_ASKED)  # T033B

    @model_validator(mode="after")
    def _shape(self) -> "DialogueReply":
        if not self.utterance.strip():
            raise ValueError("utterance is blank")
        if (self.intent == "order") != (self.order_proposal is not None):
            raise ValueError("an order intent and an order_proposal go together")
        if len(set(self.new_revelations)) != len(self.new_revelations):
            raise ValueError("new_revelations repeats a fact")
        return self


class DialogueResponse(Record):
    contract_version: Literal[1] = CONTRACT_VERSION
    request_id: Hex32
    save_id: Hex32
    branch_id: ID
    encounter_id: Text
    base_revision: int
    content_version: int
    prompt_version: Text
    mode: Literal["live", "mock"]
    reply: DialogueReply


class ErrorResponse(Record):
    error: ErrorCode
    request_id: Hex32 | None = None


def check_reply(
    reply: DialogueReply,
    language: Language,
    recipes: Collection[str],
    facts: Mapping[str, bool],
    options: Collection[Adjustment] = (),
) -> None:
    """Raise INVALID_RESPONSE unless `reply` is in `language`, proposes only one of `recipes`,
    tells only `facts` (fact ID -> already told) not told yet, and asks only what `options`
    offer (T033B), each once."""

    def bad(detail: str) -> AIError:
        return AIError(ErrorCode.INVALID_RESPONSE, detail)

    if (HANGUL.search(reply.utterance) is None) == (language == "ko"):
        raise bad(f"utterance is not in {language!r}")
    if reply.order_proposal and reply.order_proposal.recipe_id not in recipes:
        raise bad(f"recipe {reply.order_proposal.recipe_id!r} is not a candidate")
    for fact_id in reply.new_revelations:
        if fact_id not in facts:
            raise bad(f"fact {fact_id!r} is not one the guest may tell")
        if facts[fact_id]:
            raise bad(f"fact {fact_id!r} is already told")
    keys = [a.key for a in reply.requests]
    if len(set(keys)) != len(keys):
        raise bad("asks for the same change twice")
    for ask in reply.requests:
        if ask not in options:
            raise bad(f"request {ask.kind} {ask.way} {ask.ingredient_id} is not offered")


def parse[R: Record](model: type[R], raw: str | bytes, code: ErrorCode) -> R:
    """`raw` JSON as `model`, strictly (no unknown fields, no coercion), else `code`."""
    try:
        return model.model_validate_json(raw, strict=True)
    except ValidationError as exc:
        raise AIError(code, f"schema: {exc.errors(include_url=False)}") from None
