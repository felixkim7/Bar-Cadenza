"""A guest's memory of the bar (T027, D036; docs/RENDER_RAG_HANDOFF.md section 6): what the
guest knows from earlier visits in this save, each item with the lines or event it rests on.

The game derives its own items from the finished visits (`derived`): each fact the guest told
(with the line that told it), the tastes the order told (the greeting), and what was served.
The AI's summary of a live visit adds what was said, preferences, promises and open topics
(stored in the save, checked by ai/memory.py): one it cannot ground on a line is an
inference, never a fact, and a correction supersedes an item instead of deleting it.
Identity (name, age, personality) is content, never memory, so no summary can change it. No
pygame."""

from collections.abc import Iterable
from dataclasses import dataclass, replace

from bar_cadenza.domain.catalogue import Catalogue
from bar_cadenza.domain.encounter import Outcome, VisitRecord
from bar_cadenza.domain.session import Language

TASTES = {  # field: label, for the tastes the order told
    "en": {"likes": "likes", "dislikes": "dislikes", "favorite_spirits": "favorite spirits",
           "avoid": "will not drink"},
    "ko": {"likes": "좋아함", "dislikes": "싫어함", "favorite_spirits": "좋아하는 술",
           "avoid": "마시지 않음"},
}  # fmt: skip
SERVED = {"en": "Served {drink}: {outcome}", "ko": "{drink} 제공: {outcome}"}
NOTHING = {"en": "Nothing was served", "ko": "아무것도 내지 않음"}


@dataclass(frozen=True)
class MemoryItem:
    item_id: str
    character_id: str
    encounter_id: str  # the visit it comes from
    kind: str  # the game's: fact, tastes, event; the summary's: said, preference, promise, topic
    speaker: str  # who said it: "guest" or "bartender" ("game" for what happened)
    text: str  # in the save's language
    evidence: tuple[str, ...]  # line IDs (`line_id`), or the visit's ID for what happened
    status: str = "confirmed"  # or "inference" (the summary's reading), or "superseded"
    supersedes: str | None = None  # the item this one corrects


def line_id(encounter_id: str, index: int) -> str:
    """A line's ID: its visit and its place in the conversation."""
    return f"{encounter_id}#{index}"


def derived(visit: VisitRecord, catalogue: Catalogue, language: Language) -> list[MemoryItem]:
    """What the game itself knows the guest remembers from `visit`. A visit saved before T027
    has no line for its facts: the visit is their evidence."""
    eid, cid = visit.encounter_id, visit.character_id
    guest, at = catalogue.characters[cid], dict(visit.fact_lines)
    items = [
        MemoryItem(
            f"{eid}:fact:{fid}",
            cid,
            eid,
            "fact",
            "guest",
            getattr(guest.facts[fid].text, language),
            (line_id(eid, at[fid]),) if fid in at else (eid,),
        )
        for fid in visit.facts
        if fid in guest.facts
    ]
    if told := [
        f"{TASTES[language][field]}: {', '.join(_names(values, catalogue, language))}"
        for field, values in visit.told
        if values
    ]:
        greeted = visit.lines[:1] and visit.lines[0].speaker == "guest"
        evidence = (line_id(eid, 0),) if greeted else (eid,)
        items.append(
            MemoryItem(f"{eid}:tastes", cid, eid, "tastes", "guest", "; ".join(told), evidence)
        )
    if visit.recipe_id and visit.outcome is not Outcome.NOT_SERVED:
        drink = getattr(catalogue.recipes[visit.recipe_id].name, language)
        text = SERVED[language].format(drink=drink, outcome=visit.outcome.value)
    else:
        text = NOTHING[language]
    items.append(MemoryItem(f"{eid}:served", cid, eid, "event", "game", text, (eid,)))
    return items


def remember(
    character_id: str,
    visits: Iterable[VisitRecord],
    stored: Iterable[MemoryItem],
    catalogue: Catalogue,
    language: Language,
) -> list[MemoryItem]:
    """All the guest's items, oldest visit first, the game's before the summary's; an item a
    later one corrects is marked superseded, never dropped."""
    items = [
        item
        for visit in visits
        if visit.character_id == character_id
        for item in derived(visit, catalogue, language)
    ]
    items += [item for item in stored if item.character_id == character_id]
    replaced = {item.supersedes for item in items if item.supersedes}
    return [replace(i, status="superseded") if i.item_id in replaced else i for i in items]


def _names(values: Iterable[str], catalogue: Catalogue, language: Language) -> list[str]:
    """Flavors as they are; ingredient IDs as their names in the language."""
    found = catalogue.ingredients
    return [getattr(found[v].name, language) if v in found else str(v) for v in values]
