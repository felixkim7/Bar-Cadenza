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
        self.firsts = {v.character_id: v for v in catalogue.visits.values() if v.visit == 1}

    def reply(self, context: DialogueContext) -> DialogueReply:
        """The script's next line for the stage (before or after serving) not said yet; once
        they run out, its waiting or lingering line. A recommendation guest takes a recipe the
        bartender's last message names, if it is a candidate."""
        # the script played (T028, T032); none named: the guest's first
        script = self.visits.get(context.visit_id or "") or self.firsts[context.guest.character_id]
        lang = context.language
        served = context.drink.stage == "served"
        heard = {t.text for t in context.recent_turns if t.speaker == "guest"}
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


def mock_backend(catalogue: Catalogue, content_version: int = CONTENT_VERSION):
    """A `client.Post`: the backend's dialogue route, in-process, with the mock guest."""
    guest = MockGuest(catalogue)

    def post(body: bytes) -> tuple[int, bytes]:
        def generate(context: DialogueContext) -> str:
            return guest.reply(context).model_dump_json()

        return handle(body, catalogue, content_version, generate, "mock")

    return post
