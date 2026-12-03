"""The calibration conversations (T029, rapport_cases.json) as the game's requests, for
test_rapport.py and the backend's paid check (backend/tests/test_backend.py)."""

import json
from pathlib import Path

from bar_cadenza.ai.client import build_rapport
from bar_cadenza.domain.encounter import Line, Outcome, VisitRecord

CASES = {
    case["id"]: case
    for case in json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))["cases"]
}
GUEST = "margot_hale"


def rapport_request(case, lang, catalogue):
    at = ("en", "ko").index(lang)
    lines = tuple(Line(who, texts[at]) for who, *texts in case["lines"])
    busy = [i for i, line in enumerate(case["lines"]) if line[3:] == ["busy"]]
    visits, summaries = [], {}
    if "earlier" in case:
        told = ("margot_team_lead", "margot_sews", "margot_studio")
        visits.append(
            VisitRecord(f"shift1-{GUEST}", 1, GUEST, "bees_knees", Outcome.PLEASED, (), told)
        )
        summaries[GUEST] = case["earlier"][at]
    visit = VisitRecord(
        f"shift3-{GUEST}", 3, GUEST, "bees_knees", Outcome.PLEASED, lines, mode="live"
    )
    return build_rapport(visit, busy, [*visits, visit], summaries, [], catalogue, lang, "a" * 32)


def misses(case, rapport) -> list[str]:
    """How a judged conversation differs from what `case` expects."""
    low, high, *rest = case["expect"]["score"]
    found = []
    if rapport.score is None:
        if rest != [None]:
            found.append("not judged")
    elif not low <= rapport.score <= high:
        found.append(f"score {rapport.score}, not {low}-{high}")
    for name, levels in case["expect"].items():
        if name == "score" or rapport.reply is None:
            continue
        judged = getattr(rapport.reply, name)
        level = None if judged is None else judged.level
        if levels is None or level is None:
            right = levels is level
        else:
            right = levels[0] <= level <= levels[1]
        if not right:
            found.append(f"{name} {level}, not {levels}")
    return found
