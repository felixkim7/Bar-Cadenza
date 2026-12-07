"""OpenAI calls (T025; O002 answered 2026-12-02: OpenAI with the developer's key, the dialogue
model and the embedding model set in the environment, gpt-6.1-terra and
text-embedding-3-small to start, at most $5 a day; D037).

The reply uses the Responses API with strict structured output: a JSON schema built for each
turn, so the model can only pick an allowlisted expression, a candidate recipe and a fact it
may tell; `server.parse_reply` still checks everything. Nothing is stored at OpenAI
(`store=False`), the SDK does not retry (one paid call per request; retries are T026's
policy), and only token counts are logged. Every call's cost is metered from the usage OpenAI
reports, for the daily budget (app/main.py `Allowance`).
"""

import logging
import threading
from collections.abc import Callable

from app.knowledge import DIMENSIONS, Embed
from bar_cadenza.ai.dialogue import MAX_REVELATIONS, MAX_TURN, DialogueContext
from bar_cadenza.ai.memory import (
    MAX_EVIDENCE,
    MAX_NEW,
    SummaryContext,
    SummaryRequest,
    render_summary,
)
from bar_cadenza.ai.rapport import (
    DIMENSIONS as RUBRIC,
)
from bar_cadenza.ai.rapport import (
    MAX_LEVEL,
    RapportContext,
    RapportRequest,
    bartender_lines,
    render_rapport,
)
from bar_cadenza.ai.server import Generate, render

log = logging.getLogger("bar_cadenza.backend")
# USD per million tokens (input, output): https://developers.openai.com/api/docs/pricing,
# checked 2026-12-02, standard tier, prompts under 272K tokens; cached input is counted at the
# full price. A model missing here has no price, so live dialogue stays off rather than guess.
PRICES = {"gpt-6.1-terra": (1.00, 5.00), "text-embedding-3-small": (0.02, 0.0)}
# The instructions and the context of one request, in bytes. A token is at least one byte, so
# this bounds the input a request can be billed; the context stays far below it (bounded lines,
# facts and candidates, docs/RAG_DESIGN.md), and a request over it is refused unsent.
MAX_INPUT_BYTES = 40_000
_meter = threading.local()  # USD billed on this thread since `metered` began


def cost(model: str, tokens_in: int, tokens_out: int = 0) -> float:
    """USD for these tokens of `model` (KeyError: no price)."""
    price_in, price_out = PRICES[model]
    return (tokens_in * price_in + tokens_out * price_out) / 1_000_000


def worst_case(llm: str, embedding: str, max_output_tokens: int) -> float:
    """The most one dialogue request can be billed: the largest input and output, and the
    query embedding of the longest message."""
    return cost(llm, MAX_INPUT_BYTES, max_output_tokens) + cost(embedding, 3 * MAX_TURN)


def metered[T](call: Callable[[], T]) -> tuple[T, float]:
    """`call()` and the USD its OpenAI calls were billed (they run on this thread)."""
    _meter.usd = 0.0
    result = call()
    return result, _meter.usd


def _bill(usd: float) -> None:
    _meter.usd = getattr(_meter, "usd", 0.0) + usd


class ProviderError(RuntimeError):
    """The model gave no usable reply (a refusal, or cut off). Never carries its text."""


def reply_schema(context: DialogueContext) -> dict:
    """The reply's JSON schema for this turn (strict mode: every field required, no others;
    `null` for no proposal)."""
    # a guest who named their drink may switch to another the bartender suggests (T033B),
    # never to the one they named; a greeting may order one, or none (a recommendation); any
    # other line the game calls for is only talk (T033C)
    recipes = [c.recipe_id for c in context.candidate_recipes if c.recipe_id != context.order_id]
    recipes = recipes if context.cue in ("reply", "greeting") else []
    intents = {
        "reply": ["chat", "order", "finish_visit"] if recipes else ["chat", "finish_visit"],
        "greeting": ["chat", "order"] if recipes else ["chat"],
    }.get(context.cue, ["chat"])
    untold = [f.fact_id for f in context.facts if not f.told]
    proposal = {
        "type": "object",
        "properties": {"recipe_id": {"type": "string", "enum": recipes}},
        "required": ["recipe_id"],
        "additionalProperties": False,
    }
    fields = {
        "utterance": {"type": "string"},
        "expression_id": {"type": "string", "enum": list(context.allowed_expression_ids)},
        "intent": {"type": "string", "enum": intents},
        "order_proposal": {"anyOf": [{"type": "null"}, proposal]} if recipes else {"type": "null"},
        "new_revelations": {
            "type": "array",
            "items": {"type": "string", "enum": untold} if untold else {"type": "string"},
            "maxItems": MAX_REVELATIONS if untold else 0,
        },
    }
    if context.ask_options:  # the guest may ask a change to their drink (T033B): one a turn
        fields["requests"] = {
            "type": "array",
            "items": {"anyOf": [_exactly(o.request.model_dump()) for o in context.ask_options]},
            "maxItems": 1,
        }
    return {
        "type": "object",
        "properties": fields,
        "required": list(fields),
        "additionalProperties": False,
    }


def _exactly(values: dict) -> dict:
    """A strict schema for one object with exactly these values (None as null)."""
    props = {
        k: {"type": "null"} if v is None else {"type": "string", "enum": [v]}
        for k, v in values.items()
    }
    return {
        "type": "object",
        "properties": props,
        "required": list(props),
        "additionalProperties": False,
    }


def summary_schema(request: SummaryRequest) -> dict:
    """The summary's JSON schema (T027): evidence only from the visit's lines, a correction only
    of a note sent."""
    lines = [line.line_id for line in request.lines]
    notes = [note.item_id for note in request.notes]
    memory = {
        "kind": {"type": "string", "enum": ["said", "preference", "promise", "topic"]},
        "speaker": {"type": "string", "enum": ["guest", "bartender"]},
        "text": {"type": "string"},
        "evidence": {
            "type": "array",
            "items": {"type": "string", "enum": lines} if lines else {"type": "string"},
            "minItems": 1,
            "maxItems": MAX_EVIDENCE,
        },
        "confirmed": {"type": "boolean"},
        "supersedes": (
            {"anyOf": [{"type": "null"}, {"type": "string", "enum": notes}]}
            if notes
            else {"type": "null"}
        ),
    }
    item = {
        "type": "object",
        "properties": memory,
        "required": list(memory),
        "additionalProperties": False,
    }
    fields = {
        "summary": {"type": "string"},
        "memories": {"type": "array", "items": item, "maxItems": MAX_NEW if lines else 0},
    }
    return {
        "type": "object",
        "properties": fields,
        "required": list(fields),
        "additionalProperties": False,
    }


def rapport_schema(request: RapportRequest) -> dict:
    """The judgement's JSON schema (T029): each dimension null or a level from 0 to MAX_LEVEL
    with its evidence, only the bartender's lines."""
    judged = {
        "evidence": {
            "type": "array",
            "items": {"type": "string", "enum": bartender_lines(request)},
            "minItems": 1,
            "maxItems": MAX_EVIDENCE,
        },
        "note": {"type": "string"},
        "level": {"type": "integer", "enum": list(range(MAX_LEVEL + 1))},
    }
    level = {
        "type": "object",
        "properties": judged,
        "required": list(judged),
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {name: {"anyOf": [{"type": "null"}, level]} for name in RUBRIC},
        "required": list(RUBRIC),
        "additionalProperties": False,
    }


def _ask(client, model, effort, max_output_tokens, what, rendered, schema) -> str:
    """One strict structured call; its cost is billed to this thread's meter."""
    instructions, data = rendered
    if len(instructions.encode()) + len(data.encode()) > MAX_INPUT_BYTES:
        raise ProviderError("input over its bound")  # never sent, never billed
    response = client.responses.create(
        model=model,
        instructions=instructions,
        input=data,
        text={"format": {"type": "json_schema", "name": what, "strict": True, "schema": schema}},
        reasoning={"effort": effort},
        max_output_tokens=max_output_tokens,
        store=False,
    )
    if usage := response.usage:
        log.info("%s tokens: %d in, %d out", what, usage.input_tokens, usage.output_tokens)
        _bill(cost(model, usage.input_tokens, usage.output_tokens))
    else:  # not reported: billed as the most it could be
        _bill(cost(model, MAX_INPUT_BYTES, max_output_tokens))
    parts = [p for item in response.output for p in getattr(item, "content", None) or ()]
    if any(getattr(p, "type", None) == "refusal" for p in parts):
        raise ProviderError("refusal")
    if response.status != "completed":
        raise ProviderError(f"status {response.status}")
    return response.output_text


def generator(client, model: str, effort: str, max_output_tokens: int) -> Generate:
    """A `server.Generate` calling `model` through `client` (an `openai.OpenAI`)."""

    def generate(context: DialogueContext) -> str:
        rendered, schema = render(context), reply_schema(context)
        return _ask(client, model, effort, max_output_tokens, "dialogue_reply", rendered, schema)

    return generate


def summarizer(client, model: str, effort: str, max_output_tokens: int):
    """The summary's `generate(request, context)` for `ai.memory.handle_summary` (T027)."""

    def summarize(request: SummaryRequest, context: SummaryContext) -> str:
        rendered, schema = render_summary(context), summary_schema(request)
        return _ask(client, model, effort, max_output_tokens, "memory_update", rendered, schema)

    return summarize


def judge(client, model: str, effort: str, max_output_tokens: int):
    """The rapport's `generate(request, context)` for `ai.rapport.handle_rapport` (T029)."""

    def evaluate(request: RapportRequest, context: RapportContext) -> str:
        rendered, schema = render_rapport(context), rapport_schema(request)
        return _ask(client, model, effort, max_output_tokens, "rapport", rendered, schema)

    return evaluate


def embedder(client, model: str) -> Embed:
    """An `Embed` calling `model` through `client`, at the artifact's dimensions."""

    def embed(texts: list[str]) -> list[list[float]]:
        response = client.embeddings.create(model=model, input=texts, dimensions=DIMENSIONS)
        if usage := response.usage:
            log.info("embedding tokens: %d", usage.total_tokens)
            _bill(cost(model, usage.total_tokens))
        else:
            _bill(cost(model, sum(len(t.encode()) for t in texts)))
        return [d.embedding for d in sorted(response.data, key=lambda d: d.index)]

    return embed
