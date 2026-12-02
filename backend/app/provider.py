"""OpenAI calls (T025; O002 answered 2026-12-02: OpenAI with the developer's key, the dialogue
model and the embedding model set in the environment, gpt-6.1-terra and
text-embedding-3-small to start).

The reply uses the Responses API with strict structured output: a JSON schema built for each
turn, so the model can only pick an allowlisted expression, a candidate recipe and a fact it
may tell; `server.parse_reply` still checks everything. Nothing is stored at OpenAI
(`store=False`), the SDK does not retry (one paid call per request; retries are T026's
policy), and only token counts are logged.
"""

import logging

from app.knowledge import DIMENSIONS, Embed
from bar_cadenza.ai.dialogue import MAX_REVELATIONS, DialogueContext
from bar_cadenza.ai.server import Generate, render

log = logging.getLogger("bar_cadenza.backend")


class ProviderError(RuntimeError):
    """The model gave no usable reply (a refusal, or cut off). Never carries its text."""


def reply_schema(context: DialogueContext) -> dict:
    """The reply's JSON schema for this turn (strict mode: every field required, no others;
    `null` for no proposal)."""
    recipes = [c.recipe_id for c in context.candidate_recipes]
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
        "intent": {
            "type": "string",
            "enum": ["chat", "order", "finish_visit"] if recipes else ["chat", "finish_visit"],
        },
        "order_proposal": {"anyOf": [{"type": "null"}, proposal]} if recipes else {"type": "null"},
        "new_revelations": {
            "type": "array",
            "items": {"type": "string", "enum": untold} if untold else {"type": "string"},
            "maxItems": MAX_REVELATIONS if untold else 0,
        },
    }
    return {
        "type": "object",
        "properties": fields,
        "required": list(fields),
        "additionalProperties": False,
    }


def generator(client, model: str, effort: str, max_output_tokens: int) -> Generate:
    """A `server.Generate` calling `model` through `client` (an `openai.OpenAI`)."""

    def generate(context: DialogueContext) -> str:
        instructions, data = render(context)
        schema = reply_schema(context)
        response = client.responses.create(
            model=model,
            instructions=instructions,
            input=data,
            text={
                "format": {
                    "type": "json_schema",
                    "name": "dialogue_reply",
                    "strict": True,
                    "schema": schema,
                }
            },
            reasoning={"effort": effort},
            max_output_tokens=max_output_tokens,
            store=False,
        )
        if usage := response.usage:
            log.info("dialogue tokens: %d in, %d out", usage.input_tokens, usage.output_tokens)
        parts = [p for item in response.output for p in getattr(item, "content", None) or ()]
        if any(getattr(p, "type", None) == "refusal" for p in parts):
            raise ProviderError("refusal")
        if response.status != "completed":
            raise ProviderError(f"status {response.status}")
        return response.output_text

    return generate


def embedder(client, model: str) -> Embed:
    """An `Embed` calling `model` through `client`, at the artifact's dimensions."""

    def embed(texts: list[str]) -> list[list[float]]:
        response = client.embeddings.create(model=model, input=texts, dimensions=DIMENSIONS)
        if usage := response.usage:
            log.info("embedding tokens: %d", usage.total_tokens)
        return [d.embedding for d in sorted(response.data, key=lambda d: d.index)]

    return embed
