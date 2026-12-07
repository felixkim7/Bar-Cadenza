"""What the backend does with one dialogue request (T024; D036, docs/RENDER_RAG_HANDOFF.md
sections 4, 5 and 7), runnable in-process so the mock exercises the whole path; the Render API
(backend/app/, T025) runs it with the live generator and the vector retriever. Nothing here
calls a network or a provider; no pygame.

1. The request is player-supplied data: parsed strictly, then checked against canonical
   content (IDs, content version, bounds).
2. Which of the guest's facts they may tell is decided by rule first (`eligible_facts`); only
   those are ranked for this turn (`Retriever`), and every hit is checked again. Unrevealed
   facts never reach the prompt, so no "keep this secret" instruction is needed.
3. Recipe candidates are chosen in code from what the bartender can make.
4. The model gets the trusted instructions and the context as separate data (`render`); its
   reply is checked before it leaves.
"""

import hashlib
import json
import re
import unicodedata
from collections.abc import Callable, Collection, Sequence
from typing import Literal, get_args

from bar_cadenza.ai.dialogue import (
    AIError,
    AskOption,
    Candidate,
    DialogueContext,
    DialogueReply,
    DialogueRequest,
    DialogueResponse,
    ErrorCode,
    ErrorResponse,
    GuestFact,
    Profile,
    Relationship,
    check_reply,
    parse,
)
from bar_cadenza.app.paths import resource_root
from bar_cadenza.domain.catalogue import Catalogue, Expression, Fact, Preferences, RecipeDefinition
from bar_cadenza.domain.session import Language
from bar_cadenza.systems import progression, requests
from bar_cadenza.systems.recipe_book import fold

PROMPT_VERSION = "customer_dialogue_v8"  # prompts/<version>.txt; a change is a new version
MAX_BODY = 64 * 1024  # bytes of one request
MAX_FACTS = 4  # character records per turn (handoff section 5; tune with fixtures)
MAX_CANDIDATES = 3  # recipe candidates per turn
TALKED_TURNS = 4  # recent lines whose recipe names make candidates (T033B)
STATUS = {
    ErrorCode.UNAUTHORIZED: 401,
    ErrorCode.INVALID_CONTEXT: 400,
    ErrorCode.RATE_LIMITED: 429,
    ErrorCode.BUDGET_EXHAUSTED: 402,
    ErrorCode.CONTENT_VERSION_MISMATCH: 409,
    ErrorCode.PROVIDER_UNAVAILABLE: 503,
    ErrorCode.INVALID_RESPONSE: 502,
    ErrorCode.RESULT_UNAVAILABLE: 410,
}

# Ranks the eligible facts (texts in the language) for a query, best first: `keyword_retrieve`
# here, the vector retriever on the backend (backend/app/knowledge.py).
Retriever = Callable[[str, Language, Sequence[GuestFact], int], list[GuestFact]]
# The recipe among these IDs most like the query, or None (the backend's vector search).
Matcher = Callable[[str, Language, Sequence[str]], str | None]
Generate = Callable[[DialogueContext], str]  # the model's reply as JSON text


def eligible_facts(
    catalogue: Catalogue,
    character_id: str,
    served: bool,
    told: Collection[str] = (),
    visit_id: str | None = None,
) -> list[Fact]:
    """The facts the guest may tell now, in the visit playing the script `visit_id` (None:
    their first visit's): stable facts always; a private fact once it is told, or once a line
    reveals it: of an earlier visit's script for no higher a relationship stage (T028, T032),
    or of this script at a part of the visit it has reached (before serving from the start,
    after serving once served). A later visit's secret, or a higher stage's, never comes up
    early: a casual return does not tell the story return's.
    ponytail: derived from the authored scripts; an explicit condition per fact when
    generated guests (T034) need one."""
    guest = catalogue.characters[character_id]
    own = [v for v in catalogue.visits.values() if v.character_id == character_id]
    script = catalogue.visits.get(visit_id) if visit_id else None
    script = script or min(own, key=lambda v: v.visit, default=None)
    lines = []
    if script is not None:
        p, bar = catalogue.progression, progression.needs(catalogue.progression, script.stage)
        for s in own:
            if s.visit < script.visit and progression.needs(p, s.stage) <= bar:
                lines += [*s.before_serving, *s.after_serving]
        lines += [*script.before_serving, *(script.after_serving if served else ())]
    opened = {f for line in lines for f in line.reveals} | set(told)
    return [*guest.stable_facts, *(f for f in guest.private_facts if f.fact_id in opened)]


def _trigrams(text: str) -> set[str]:
    folded = fold(text)
    return {folded[i : i + 3] for i in range(len(folded) - 2)}


def keyword_retrieve(
    query: str, language: Language, facts: Sequence[GuestFact], k: int
) -> list[GuestFact]:
    """The baseline retriever: shared letter trigrams with the query (Hangul by its letters,
    so 드레스를 finds 드레스), ties in authored order. No embeddings, no network."""
    wanted = _trigrams(query)
    ranked = sorted(enumerate(facts), key=lambda p: (-len(wanted & _trigrams(p[1].text)), p[0]))
    return [fact for _, fact in ranked[:k]]


def _plain(text: str) -> str:
    """`text` without case or accents, Hangul in whole syllables."""
    letters = unicodedata.normalize("NFKD", text.casefold())
    return unicodedata.normalize("NFC", "".join(c for c in letters if not unicodedata.combining(c)))


def mentions(text: str, name: str) -> bool:
    """Whether `text` names `name`, ignoring case, accents, spaces and punctuation, as words
    of its own: never inside one ("hobby" is no B&B), though a Korean particle may follow."""
    letters = r"[\W_]*".join(re.escape(c) for c in _plain(name) if c.isalnum())
    return re.search(rf"(?<!\w){letters}(?:e?s)?(?![a-z0-9])", _plain(text)) is not None


def candidate_recipes(
    catalogue: Catalogue,
    available: Collection[str],
    tastes: Preferences,
    said: str = "",
    named: str | None = None,
    similar: str | None = None,
    k: int = MAX_CANDIDATES,
    seed: str = "",
    talk: str = "",
) -> list[RecipeDefinition]:
    """Up to `k` of the `available` recipes (locked ones never leave code), best first: the
    one the guest named, those the bartender's last message names exactly (either language),
    those named in the recent `talk` by either side (a drink the guest suggested, T033B), the
    one most like that message (`similar`, from vector search: exact names come first),
    then by the guest's tastes, equals in an order of the `seed`'s (one per visit, so the same
    few of a big catalogue are not offered every time). A recipe with something the guest
    avoids is left out."""
    avoid = set(tastes.avoid)

    def used(r: RecipeDefinition) -> set[str]:
        return {i.ingredient_id for i in r.ingredients} | set(r.muddled)

    def rank(r: RecipeDefinition) -> tuple:
        flavors = set(r.flavor_tags)
        taste = (
            2 * len(flavors & set(tastes.likes))
            + 3 * len(used(r) & set(tastes.favorite_spirits))
            - 3 * len(flavors & set(tastes.dislikes))
        )
        said_it = any(mentions(said, n) for n in (r.name.en, r.name.ko))
        talked = any(mentions(talk, n) for n in (r.name.en, r.name.ko))
        tie = hashlib.sha256(f"{seed}:{r.recipe_id}".encode()).digest()
        return (r.recipe_id != named, not said_it, not talked, r.recipe_id != similar, -taste, tie)

    pool = [catalogue.recipes[rid] for rid in available]
    return sorted((r for r in pool if not used(r) & avoid), key=rank)[:k]


def assemble(
    request: DialogueRequest,
    catalogue: Catalogue,
    retrieve: Retriever = keyword_retrieve,
    match: Matcher | None = None,
) -> DialogueContext:
    """The model's context for `request`, after checking its IDs against canonical content.
    `match` (vector search) adds the recipe most like the bartender's last message."""
    guest = catalogue.characters.get(request.character_id)
    problems = []
    if guest is None:
        problems.append(f"unknown character {request.character_id!r}")
    recipes = request.available_recipe_ids
    problems += [f"unknown recipe {r!r}" for r in recipes if r not in catalogue.recipes]
    if request.order_recipe_id and request.order_recipe_id not in request.available_recipe_ids:
        problems.append(f"order {request.order_recipe_id!r} is not available")
    tastes = request.told_tastes
    named = [*tastes.favorite_spirits, *tastes.avoid, *request.drink.poured_ml]
    problems += [f"unknown ingredient {i!r}" for i in named if i not in catalogue.ingredients]
    if guest:
        problems += [f"unknown fact {f!r}" for f in request.told_facts if f not in guest.facts]
    script = catalogue.visits.get(request.visit_id) if request.visit_id else None
    if request.visit_id and (script is None or script.character_id != request.character_id):
        problems.append(f"visit {request.visit_id!r} is not the guest's")
    elif script and request.visit_number and request.visit_number < script.visit:
        problems.append(f"visit {request.visit_id!r} is not for a visit {request.visit_number}")
    p = catalogue.progression
    stage = next((s for s in p.stages if s.stage_id == request.stage), None) if p else None
    if request.stage and stage is None:
        problems.append(f"unknown stage {request.stage!r}")
    elif stage and script and progression.needs(p, script.stage) > stage.bond:
        problems.append(f"visit {request.visit_id!r} needs more than stage {stage.stage_id!r}")
    if request.last_recipe_id and request.last_recipe_id not in catalogue.recipes:
        problems.append(f"unknown recipe {request.last_recipe_id!r}")
    order_recipe = catalogue.recipes.get(request.order_recipe_id or "")
    if request.asked and order_recipe is None:  # requests change a named order (T033B)
        problems.append("requests without a named order")
    elif request.asked:
        problems += requests.problems(catalogue, order_recipe, request.asked)
    if problems:
        raise AIError(ErrorCode.INVALID_CONTEXT, "; ".join(problems))

    lang = request.language
    said = next((t.text for t in reversed(request.recent_turns) if t.speaker == "bartender"), "")
    told = set(request.told_facts)
    served = request.drink.stage == "served"
    visit = request.visit_number or (script.visit if script else 1)  # the real count (T032)
    eligible = eligible_facts(catalogue, guest.character_id, served, told, request.visit_id)
    pool = [
        GuestFact(fact_id=f.fact_id, text=getattr(f.text, lang), told=f.fact_id in told)
        for f in eligible
    ]
    allowed = {f.fact_id for f in eligible}
    facts = {f.fact_id: f for f in retrieve(said, lang, pool, MAX_FACTS) if f.fact_id in allowed}
    order = request.order_recipe_id
    similar = match(said, lang, recipes) if match and said.strip() else None
    visit_seed = f"{request.save_id}:{request.encounter_id}"
    talk = " ".join(t.text for t in request.recent_turns[-TALKED_TURNS:])
    first, last = order, request.last_recipe_id
    if request.cue == "greeting":  # their last drink first, then their script's (T033C)
        first, similar = last, script.recipe_id if script else None
    recipes = candidate_recipes(
        catalogue, recipes, guest.preferences, said, first, similar, seed=visit_seed, talk=talk
    )
    return DialogueContext(
        language=lang,
        guest=Profile(
            character_id=guest.character_id,
            name=getattr(guest.name, lang),
            age_years=guest.age_years,
            appearance=guest.appearance,
            personality=guest.personality,
            voice=guest.voice,
            tastes=guest.preferences,
        ),
        facts=tuple(facts.values()),
        told_tastes=tastes,
        order=getattr(catalogue.recipes[order].name, lang) if order else None,
        order_id=order,
        visit_number=visit,
        visit_id=script.visit_id if script else None,
        relationship=Relationship(stage=stage.stage_id, manner=stage.manner) if stage else None,
        memory_summary=request.memory_summary,
        memories=request.memories,
        recent_turns=request.recent_turns,
        candidate_recipes=tuple(
            Candidate(
                recipe_id=r.recipe_id,
                name=getattr(r.name, lang),
                ingredients=tuple(
                    getattr(catalogue.ingredients[i.ingredient_id].name, lang)
                    for i in r.ingredients
                ),
                flavors=r.flavor_tags,
            )
            for r in recipes
        ),
        drink=request.drink,
        allowed_expression_ids=get_args(Expression),
        phase=request.phase,
        bartender_busy=request.bartender_busy,
        ask_options=ask_options(catalogue, request),
        asked=request.asked,
        cue=request.cue,
        last_drink=getattr(catalogue.recipes[last].name, lang) if last else None,
        asked_before=request.asked_before,
    )


def ask_options(catalogue: Catalogue, request: DialogueRequest) -> tuple[AskOption, ...]:
    """What the guest may still ask of their named drink (T033B): only for a game that takes
    requests, a named order and a drink not served yet, in a reply (never a line the game
    calls for, T033C); each with its ingredient's name in the request's language."""
    recipe = catalogue.recipes.get(request.order_recipe_id or "")
    served = request.drink.stage == "served"
    if not request.can_ask or recipe is None or served or request.cue != "reply":
        return ()
    found = requests.offered(catalogue, recipe, request.available_recipe_ids, request.asked)
    lang = request.language
    return tuple(
        AskOption(
            request=a,
            name=getattr(catalogue.ingredients[a.ingredient_id].name, lang)
            if a.ingredient_id
            else None,
        )
        for a in found
    )


def render(context: DialogueContext) -> tuple[str, str]:
    """The provider request: the trusted instructions (a fixed, versioned file) and the
    context as JSON data, sent separately so nothing the player typed is ever an instruction."""
    instructions = (resource_root() / f"prompts/{PROMPT_VERSION}.txt").read_text(encoding="utf-8")
    return instructions, context.model_dump_json()


def parse_reply(raw: str | bytes, context: DialogueContext) -> DialogueReply:
    """The model's reply, checked against the contract and this turn's context. An "order"
    with no proposal has nothing to order: it is read as "chat" (the model's slip, which the
    contract would refuse: T033B's paid check). A named order's own recipe is not proposed."""
    reply = parse(DialogueReply, _nothing_ordered(raw), ErrorCode.INVALID_RESPONSE)
    told = {f.fact_id: f.told for f in context.facts}
    candidates = {c.recipe_id for c in context.candidate_recipes} - {context.order_id}
    offered = [o.request for o in context.ask_options]
    check_reply(reply, context.language, candidates, told, offered)
    return reply


def _nothing_ordered(raw: str | bytes) -> str | bytes:
    """`raw` with an "order" intent and no proposal made "chat"; anything else unchanged."""
    try:
        data = json.loads(raw)
    except ValueError:
        return raw
    if (
        isinstance(data, dict)
        and data.get("intent") == "order"
        and data.get("order_proposal") is None
    ):
        return json.dumps(data | {"intent": "chat"})
    return raw


def handle(
    body: bytes,
    catalogue: Catalogue,
    content_version: int,
    generate: Generate,
    mode: Literal["live", "mock"],
    retrieve: Retriever = keyword_retrieve,
    match: Matcher | None = None,
) -> tuple[int, bytes]:
    """POST /v1/dialogue: (HTTP status, JSON body). Errors carry a code only, never the
    request's text. A failing retriever or model is PROVIDER_UNAVAILABLE."""
    request_id = None
    try:
        if len(body) > MAX_BODY:
            raise AIError(ErrorCode.INVALID_CONTEXT, f"over {MAX_BODY} bytes")
        request = parse(DialogueRequest, body, ErrorCode.INVALID_CONTEXT)
        request_id = request.request_id
        if request.content_version != content_version:
            raise AIError(ErrorCode.CONTENT_VERSION_MISMATCH)
        try:
            context = assemble(request, catalogue, retrieve, match)
            raw = generate(context)
        except AIError:
            raise
        except Exception as exc:  # a provider failure is an error code, never dialogue (T026)
            raise AIError(ErrorCode.PROVIDER_UNAVAILABLE, type(exc).__name__) from None
        reply = parse_reply(raw, context)
    except AIError as error:
        answer = ErrorResponse(error=error.code, request_id=request_id)
        return STATUS[error.code], answer.model_dump_json().encode()
    response = DialogueResponse(
        request_id=request.request_id,
        save_id=request.save_id,
        branch_id=request.branch_id,
        encounter_id=request.encounter_id,
        base_revision=request.base_revision,
        content_version=request.content_version,
        prompt_version=PROMPT_VERSION,
        mode=mode,
        reply=reply,
    )
    # A game that does not take requests (the released package, D043) never gets the field.
    hidden = None if request.can_ask else {"reply": {"requests"}}
    return 200, response.model_dump_json(exclude=hidden).encode()
