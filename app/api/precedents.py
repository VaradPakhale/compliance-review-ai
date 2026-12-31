"""Build the "Similar past decisions" panel. It changes nothing and decides nothing."""

from collections.abc import Callable
from typing import Any

from app.api.review import NOT_CHECKED, analysis_state, plural
from app.api.store import Record
from app.masking.masker import MaskResult, mask_text
from app.precedent.lookup import WEAK_BELOW, Match, Matches

FAILED = (
    "Similar past decisions could not be loaded. This does not affect the analysis, and you can "
    "still decide. To try again, close this panel and open it."
)
NO_DECISIONS = "There are no past decisions to compare with yet."
NONE_COMPARED = "No past decision could be compared yet."
ALL_WEAK = "No close match was found. These documents may have little to do with this one."
SCALE = (
    "A similarity of 1 means almost the same words and subject. In a small test, even documents "
    f"of different types often scored about 0.94, so a score below {WEAK_BELOW} is a weak match."
)

NO_RULES = "None"
RULES_NOT_KNOWN = "Not known, because the AI did not check that document."
RULES_INCOMPLETE = "The AI did not check all of that document, so there may be more."


def hide_details(note: str, saved: MaskResult) -> str:
    """Mask a note on this computer. saved is the masking of the document it was written for.

    It holds every client detail found there and the names entered at upload, so those are
    hidden even if the masker would miss them in the note. Nothing is saved or sent.
    """
    return mask_text(note, earlier=saved).masked_text


def build_card(record: Record, match: Match, saved: MaskResult) -> dict[str, Any]:
    """There is no file name here, because it can hold the name of another client."""
    analysis = record.analysis
    rules = [f"{r.rule_id}: {r.title}" for r in analysis.rules]
    if analysis_state(analysis) == NOT_CHECKED:
        rules_message = RULES_NOT_KNOWN
    elif not analysis.result.complete:
        rules_message = RULES_INCOMPLETE
    else:
        rules_message = None if rules else NO_RULES
    return {
        "document_id": record.document_id,
        "document_type": record.document_type,
        "decision": record.decision,
        "officer": record.officer,
        "decided_at": record.decided_at,
        "note": hide_details(record.note, saved) if record.note else None,
        "rules": rules,
        "rules_message": rules_message,
        "similarity": match.similarity,
        "match": "Weak match" if match.weak else "Close match",
    }


def build_precedents(
    found: Matches, decided: list[Record], load: Callable[[str], MaskResult]
) -> dict[str, Any]:
    records = {record.document_id: record for record in decided}
    messages = []
    if not found.closest:
        messages.append(NONE_COMPARED if found.not_compared else NO_DECISIONS)
    elif found.closest[0].weak:
        messages.append(ALL_WEAK)
    if found.not_compared:
        was = "was" if found.not_compared == 1 else "were"
        messages.append(
            f"{plural(found.not_compared, 'past decision')} {was} not compared. "
            "Close this panel and open it again to continue."
        )
    return {
        "failed": False,
        "message": " ".join(messages) or None,
        "scale": SCALE if found.closest else None,
        "matches": [
            build_card(records[m.document_id], m, load(m.document_id)) for m in found.closest
        ],
    }


def failed_precedents() -> dict[str, Any]:
    return {"failed": True, "message": FAILED, "scale": None, "matches": []}
