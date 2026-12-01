"""The guest journal (T023): what the player has learned about each guest they have met, from
the saved visits and the one under way. A fact is here only once a line has revealed it, and
a taste only once the guest told it; private backstory never shows otherwise (GAME_DESIGN)."""

from dataclasses import dataclass, field

from bar_cadenza.domain.catalogue import Catalogue, Fact, Preferences
from bar_cadenza.domain.encounter import VisitRecord


@dataclass
class Guest:
    character_id: str
    visits: list[VisitRecord] = field(default_factory=list)  # finished, oldest first
    facts: list[Fact] = field(default_factory=list)  # in the order told
    told: Preferences = Preferences()  # every taste told, in the order told
    here: bool = False  # at the bar now


def journal(
    catalogue: Catalogue, visits: list[VisitRecord], live: VisitRecord | None = None
) -> list[Guest]:
    """Each guest met, the one at the bar (`live`, the visit under way) first, then the most
    recently seen. Visits or facts the content no longer has are left out."""
    guests: dict[str, Guest] = {}
    records = [(v, False) for v in visits]
    if live and live.encounter_id not in {v.encounter_id for v in visits}:
        records.append((live, True))  # not if it was just saved
    for record, here in records:
        if (profile := catalogue.characters.get(record.character_id)) is None:
            continue
        guest = guests.pop(record.character_id, None) or Guest(record.character_id)
        guests[record.character_id] = guest  # last seen goes last
        if here:
            guest.here = True
        else:
            guest.visits.append(record)
        for fid in record.facts:
            if (fact := profile.facts.get(fid)) and fact not in guest.facts:
                guest.facts.append(fact)
        guest.told = Preferences(
            **{
                k: tuple(dict.fromkeys((*getattr(guest.told, k), *getattr(record.told, k))))
                for k in Preferences.model_fields
            }
        )
    return list(reversed(guests.values()))
