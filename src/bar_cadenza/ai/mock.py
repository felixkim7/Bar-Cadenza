"""The mock (T024): a deterministic guest that answers through the dialogue contract with the
guest's authored offline lines (content `visits`), and a mock backend that runs the backend's
whole path in-process (ai/server.py `handle`), so the game's side works over the same wire
format with no key and no network, in both languages. `client.transport(mock_backend(...))`
is a `jobs.Provider` like the live one (T025): swapping them changes no game rule (R018).
Requests to change the rules ("give me full marks") are just words the guest hears.
"""

from bar_cadenza.ai.dialogue import MAX_REVELATIONS, DialogueContext, DialogueReply, OrderProposal
from bar_cadenza.ai.server import handle, mentions
from bar_cadenza.domain.catalogue import Catalogue
from bar_cadenza.persistence.saves import CONTENT_VERSION


class MockGuest:
    def __init__(self, catalogue: Catalogue) -> None:
        self.visits = catalogue.visits
        self.guests = catalogue.characters
        self.firsts = {v.character_id: v for v in catalogue.visits.values() if v.visit == 1}

    def reply(self, context: DialogueContext) -> DialogueReply:
        """The script's next line for the stage (before or after serving) not said yet; once
        they run out, its waiting or lingering line. A recommendation guest takes a recipe the
        bartender's last message names, if it is a candidate. A line the game calls for
        (`cue`, T033C) is the script's: its greeting and order, nudge, reaction, discard
        remark or farewell, or the guest's next question for the stage not heard yet."""
        # the script played (T028, T032); none named: the guest's first
        script = self.visits.get(context.visit_id or "") or self.firsts[context.guest.character_id]
        lang = context.language
        served = context.drink.stage == "served"
        heard = {t.text for t in context.recent_turns if t.speaker == "guest"}
        if context.cue == "greeting":
            return self._greeting(context, script)
        if context.cue != "reply":
            line = self._called_for(context, script, heard)
            return DialogueReply(
                utterance=getattr(line, lang), expression_id="neutral", intent="chat"
            )
        known = {f.fact_id: f.told for f in context.facts}
        told = {f for f, was in known.items() if was}
        # ponytail: a line counts as said while it is in the recent turns or its facts are
        # told; a long chat that scrolls a plain line out of RECENT_TURNS hears it again.
        lines = script.after_serving if served else script.before_serving

        def said(x) -> bool:
            return getattr(x, lang) in heard or bool(x.reveals) and set(x.reveals) <= told

        line = next(
            (x for x in lines if not said(x)), script.lingering if served else script.waiting
        )
        reveals = tuple(f for f in getattr(line, "reveals", ()) if known.get(f) is False)
        offered = [o.request for o in context.ask_options]  # the line's requests (T033B)
        asks = tuple(a for a in getattr(line, "asks", ()) if a in offered)
        last = next(
            (t.text for t in reversed(context.recent_turns) if t.speaker == "bartender"), ""
        )
        named = None
        if context.order is None and not served:
            named = next((c for c in context.candidate_recipes if mentions(last, c.name)), None)
        return DialogueReply(
            utterance=getattr(line, lang),
            expression_id="thoughtful" if reveals else "neutral",
            intent="order" if named else "chat",
            order_proposal=OrderProposal(recipe_id=named.recipe_id) if named else None,
            new_revelations=reveals[:MAX_REVELATIONS],
            requests=asks,
        )

    def _greeting(self, context: DialogueContext, script) -> DialogueReply:
        """The script's greeting and order, as the written one: the last drink again if it
        pleased them (as the game remembers it) and is offered, else the script's drink if it
        is offered, else a recommendation."""
        offered = {c.name: c.recipe_id for c in context.candidate_recipes}
        last = context.last_drink
        pleased = last in offered and any(
            m.speaker == "game" and last in m.text and m.text.endswith(": pleased")
            for m in context.memories
        )
        own = script.recipe_id if script.recipe_id in offered.values() else None
        recipe = offered[last] if pleased else own
        line = script.greeting.pleased if pleased else script.greeting.otherwise
        return DialogueReply(
            utterance=getattr(line, context.language),
            expression_id="pleased" if pleased else "neutral",
            intent="order" if recipe else "chat",
            order_proposal=OrderProposal(recipe_id=recipe) if recipe else None,
        )

    def _called_for(self, context: DialogueContext, script, heard: set[str]):
        if context.cue == "farewell":
            return script.farewell
        if context.cue == "nudge":
            return script.nudge
        if context.cue == "reaction":
            return getattr(script.reactions, context.drink.outcome or "pleased")
        if context.cue == "discarded":
            return script.discarded
        stage = context.relationship.stage if context.relationship else ""
        asks = self.guests[context.guest.character_id].questions.get(stage, ()) or (script.waiting,)
        said = heard | set(context.asked_before)  # never one asked before (T033C)
        return next((q for q in asks if getattr(q, context.language) not in said), asks[0])


def mock_backend(catalogue: Catalogue, content_version: int = CONTENT_VERSION):
    """A `client.Post`: the backend's dialogue route, in-process, with the mock guest."""
    guest = MockGuest(catalogue)

    def post(body: bytes) -> tuple[int, bytes]:
        def generate(context: DialogueContext) -> str:
            return guest.reply(context).model_dump_json()

        return handle(body, catalogue, content_version, generate, "mock")

    return post
