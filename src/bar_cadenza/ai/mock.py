"""The mock provider (T024): a deterministic guest that answers through the dialogue contract
with the guest's authored offline lines (content `visits`), so the AI path runs with no key and
no network, in both languages. It is a `jobs.Provider` like the live one (T025), so swapping
them changes no game rule (R018). Requests to change the rules ("give me full marks") are just
words the guest hears; the contract has no field to act on them.
"""

import threading

from bar_cadenza.ai.context import mentions
from bar_cadenza.ai.dialogue import (
    MAX_REVELATIONS,
    DialogueContext,
    DialogueReply,
    OrderProposal,
)
from bar_cadenza.ai.jobs import JobRequest
from bar_cadenza.domain.catalogue import Catalogue


class MockGuest:
    def __init__(self, catalogue: Catalogue) -> None:
        self.scripts = {v.character_id: v for v in catalogue.visits.values()}

    def __call__(self, request: JobRequest, cancel: threading.Event) -> str:
        return self.reply(request.payload).model_dump_json()

    def reply(self, context: DialogueContext) -> DialogueReply:
        """The script's next line for the stage (before or after serving) not said yet; once
        they run out, its waiting or lingering line. A recommendation guest takes a recipe the
        bartender's last message names, if it is a candidate."""
        script, lang = self.scripts[context.guest.character_id], context.language
        served = context.drink.stage == "served"
        heard = {t.text for t in context.recent_turns if t.speaker == "guest"}
        told = {fact_id for fact_id, fact in context.facts.items() if fact.told}
        # ponytail: a line counts as said while it is in the recent turns or its facts are
        # told; a long chat that scrolls a plain line out of RECENT_TURNS hears it again.
        lines = script.after_serving if served else script.before_serving

        def said(x) -> bool:
            return getattr(x, lang) in heard or bool(x.reveals) and set(x.reveals) <= told

        line = next(
            (x for x in lines if not said(x)), script.lingering if served else script.waiting
        )
        reveals = tuple(f for f in getattr(line, "reveals", ()) if f not in told)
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
        )
