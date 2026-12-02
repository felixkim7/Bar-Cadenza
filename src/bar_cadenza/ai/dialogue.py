"""The dialogue contract (T024, DATA_MODELS "AI request envelope" and "Dialogue response
contract"): what code sends a provider for a guest's reply, what may come back, and the check
a reply passes before the game may use it. No pygame, no provider SDK, no network.

The envelope is `jobs.JobRequest` (request ID, encounter ID, conversation revision, kind) with
a `DialogueContext` as its payload (language and contract version inside). Any provider, the
mock included, is a `jobs.Provider`: it gets the request and returns the reply as JSON text.

A reply is a suggestion. `parse_reply` rejects anything outside the contract: unknown fields
(a score, XP or money has no field to travel in), an expression off the allowlist, a recipe
that is not one of this turn's candidates, a fact that is not the guest's or is already told,
the wrong language. Game code still decides whether to accept an order or end the visit.
"""

import re
from typing import Literal

from pydantic import Field, ValidationError, model_validator

from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.catalogue import ID, Expression, Flavor, Preferences, Record, Text
from bar_cadenza.domain.encounter import Outcome, Phase
from bar_cadenza.domain.session import Language

CONTRACT_VERSION = 1
PROMPT = "prompts/customer_dialogue_v1.txt"  # the trusted instructions, versioned by name
MAX_UTTERANCE = 600  # characters in one reply
MAX_REVELATIONS = 2  # facts one reply may tell
HANGUL = re.compile(r"[가-힣ㄱ-ㆎ]")  # syllables and compatibility letters


# --- what code sends: an immutable snapshot, data only ---
class Turn(Record):
    speaker: Literal["bartender", "guest"]
    text: str  # the player's words stay data here, never instructions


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
    stable_facts: tuple[GuestFact, ...]
    tastes: Preferences  # the guest's own (spirits and avoided ingredients as IDs)


class Candidate(Record):
    """A recipe the bartender can make now, chosen in code (context.candidate_recipes)."""

    recipe_id: ID
    name: str
    ingredients: tuple[str, ...]
    flavors: tuple[Flavor, ...]


class DrinkSnapshot(Record):
    stage: Literal["not_started", "in_progress", "served"]
    poured_ml: dict[str, int] = {}  # ingredient name -> ml that went into the drink
    outcome: Outcome | None = None  # served: how it went, never the scores
    share_left: float = 1.0  # served: what is still in the glass


class DialogueContext(Record):
    contract_version: Literal[1] = CONTRACT_VERSION
    language: Language
    guest: Profile
    private_facts: tuple[GuestFact, ...]  # the guest's own; tell them only if it feels natural
    told_tastes: Preferences  # what the bartender has learned of the guest's tastes
    order: str | None  # the recipe the guest named; None: they asked for a recommendation
    memory_summary: str = ""  # earlier visits (T027)
    recent_turns: tuple[Turn, ...]
    candidate_recipes: tuple[Candidate, ...]
    drink: DrinkSnapshot
    allowed_expression_ids: tuple[Expression, ...]
    phase: Phase
    bartender_busy: bool  # hands busy pouring, shaking or stirring: do not press for an answer

    @property
    def facts(self) -> dict[str, GuestFact]:
        return {f.fact_id: f for f in (*self.guest.stable_facts, *self.private_facts)}


# --- what may come back ---
class OrderProposal(Record):
    recipe_id: ID


class DialogueReply(Record):
    utterance: Text = Field(max_length=MAX_UTTERANCE)
    expression_id: Expression
    intent: Literal["chat", "order", "finish_visit"]
    order_proposal: OrderProposal | None = None
    new_revelations: tuple[ID, ...] = Field(default=(), max_length=MAX_REVELATIONS)

    @model_validator(mode="after")
    def _shape(self) -> "DialogueReply":
        if not self.utterance.strip():
            raise ValueError("utterance is blank")
        if (self.intent == "order") != (self.order_proposal is not None):
            raise ValueError("an order intent and an order_proposal go together")
        if len(set(self.new_revelations)) != len(self.new_revelations):
            raise ValueError("new_revelations repeats a fact")
        return self


class ReplyRejected(ValueError):
    """A reply outside the contract. It is an error, never shown as the guest's speech."""


def parse_reply(raw: str | bytes, context: DialogueContext) -> DialogueReply:
    """The provider's JSON reply, checked against the contract and this turn's context."""
    try:
        reply = DialogueReply.model_validate_json(raw, strict=True)
    except ValidationError as exc:
        raise ReplyRejected(f"schema: {exc.errors(include_url=False)}") from None
    if (HANGUL.search(reply.utterance) is None) == (context.language == "ko"):
        raise ReplyRejected(f"utterance is not in {context.language!r}")
    if reply.expression_id not in context.allowed_expression_ids:
        raise ReplyRejected(f"expression {reply.expression_id!r} is not allowed")
    candidates = {c.recipe_id for c in context.candidate_recipes}
    if reply.order_proposal and reply.order_proposal.recipe_id not in candidates:
        raise ReplyRejected(f"recipe {reply.order_proposal.recipe_id!r} is not a candidate")
    facts = context.facts
    for fact_id in reply.new_revelations:
        if fact_id not in facts:
            raise ReplyRejected(f"fact {fact_id!r} is not the guest's")
        if facts[fact_id].told:
            raise ReplyRejected(f"fact {fact_id!r} is already told")
    return reply


def render(context: DialogueContext) -> tuple[str, str]:
    """The provider request: the trusted instructions (a fixed, versioned file) and the
    context as JSON data, sent separately so nothing the player typed is ever an instruction."""
    instructions = (resource_root() / PROMPT).read_text(encoding="utf-8")
    return instructions, context.model_dump_json()
