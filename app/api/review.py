"""Build what the officer sees. Real names are put back here, and nowhere earlier."""

from itertools import pairwise
from typing import Any

from app.absence.result import MESSAGES as DISCLOSURE_MESSAGES
from app.absence.result import DisclosureResult
from app.api.store import Analysis, Record
from app.api.text_checks import warnings_for
from app.inspection.result import MESSAGES, SectionResult
from app.inspection.validator import DUPLICATE, Flag, make_position
from app.masking.masker import MaskResult, restore_text, unmask_text

NOT_ANALYSED = "not analysed"
NOT_CHECKED = "not checked"  # an analysis was tried, but no section was checked
INCOMPLETE = "incomplete"
COMPLETE = "complete"

START_CHARS = 60

NOT_FOUND = "This disclosure was not found in the document."
NOT_PROVEN = "The AI could not prove this disclosure is present. Please check yourself."


def plural(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


def analysis_state(analysis: Analysis | None) -> str:
    if analysis is None:
        return NOT_ANALYSED
    if analysis.complete:
        return COMPLETE
    # Also true if there are no sections, because the whole document failed.
    if all(s.status == "not checked" for s in analysis.result.sections):
        return NOT_CHECKED
    return INCOMPLETE


def approval(record: Record) -> dict[str, Any]:
    """Say if approval is possible now. The decision endpoint uses this too."""
    state = analysis_state(record.analysis)
    possible, message = False, None
    if record.decision:
        message = f"This document is already {record.decision}. A decision is final."
    elif state == NOT_ANALYSED:
        message = "This document has not been analysed yet. Analyse it first."
    elif state == NOT_CHECKED:
        message = (
            "No section was checked, so this document was never really analysed. "
            "Analyse it again. You can still reject it."
        )
    else:
        possible = True
        if state == INCOMPLETE:
            message = (
                "Some parts were not fully checked. To approve, confirm that you accept "
                "an incomplete analysis."
            )
    return {
        "possible": possible,
        "needs_confirmation": possible and state == INCOMPLETE,
        "message": message,
    }


def removed_flags(section: SectionResult) -> int:
    """Count flags that failed our check. A duplicate is still shown once, so it is not lost."""
    return sum(count for code, count in section.discarded.items() if code != DUPLICATE)


def needs_reading(section: SectionResult) -> bool:
    return bool(section.problem or removed_flags(section))


def analysis_text(analysis: Analysis | None) -> str:
    """The state for the officer. "complete" alone could hide that an AI flag was removed."""
    state = analysis_state(analysis)
    to_read = sum(map(needs_reading, analysis.result.sections)) if analysis else 0
    if state not in (COMPLETE, INCOMPLETE) or not to_read:
        return state
    return f"{state}, {plural(to_read, 'section')} still {'needs' if to_read == 1 else 'need'} reading"


def removed_message(count: int, place: str) -> str:
    was = "was" if count == 1 else "were"
    return (
        f"{plural(count, 'AI flag')} could not be verified and {was} removed. "
        f"Please read {place} yourself."
    )


def summarize_disclosures(result: DisclosureResult) -> str:
    if not result.checked:
        reason = DISCLOSURE_MESSAGES.get(result.problem, "")
        return f"The required disclosures were not checked. {reason}".strip()
    parts = []
    failed = sum(m.quote_failed for m in result.missing)
    if absent := len(result.missing) - failed:
        verb = "is" if absent == 1 else "are"
        parts.append(f"{plural(absent, 'required disclosure')} {verb} missing.")
    if failed:
        parts.append(f"{plural(failed, 'required disclosure')} could not be proven.")
    if result.required and not parts:
        parts.append("The AI found every required disclosure. Please check its quotes.")
    return " ".join(parts)


def summarize(analysis: Analysis | None) -> str:
    if analysis is None:
        return "This document has not been analysed yet."
    return f"{summarize_sections(analysis)} {summarize_disclosures(analysis.disclosures)}".strip()


def summarize_sections(analysis: Analysis) -> str:
    result = analysis.result
    if result.problem:
        return result.notices[0]
    if analysis_state(analysis) == NOT_CHECKED:
        reasons = dict.fromkeys(MESSAGES[s.problem] for s in result.sections)
        return " ".join(["The document was not checked.", *reasons])

    parts = []
    if failed := sum(s.status != "checked" for s in result.sections):
        verb = "was" if failed == 1 else "were"
        parts.append(
            f"The analysis is incomplete: {failed} of {plural(len(result.sections), 'section')} "
            f"{verb} not fully checked. Please read what was not checked yourself."
        )
    if result.flags:
        parts.append(f"{plural(len(result.flags), 'possible violation')} found.")
    removed = {n: c for n, s in enumerate(result.sections, start=1) if (c := removed_flags(s))}
    if removed:
        numbers = ", ".join(map(str, removed))
        place = f"section {numbers}" if len(removed) == 1 else f"sections {numbers}"
        parts.append(removed_message(sum(removed.values()), place))
    # Said only if every section was checked and nothing was flagged or removed.
    return " ".join(parts) or (
        "No violations found. The AI can miss some, so please still read the document."
    )


def build_segments(original: str, flags: list[Flag]) -> list[dict[str, Any]]:
    """Cut the text wherever a flag starts or ends.

    Each piece then has one fixed set of flags, so overlapping flags need no special case.
    """
    uses = [
        (p.original_start, p.original_end, number)
        for number, flag in enumerate(flags, start=1)
        for p in flag.positions
    ]
    cuts = sorted({0, len(original), *(u[0] for u in uses), *(u[1] for u in uses)})
    return [
        {
            "text": original[a:b],
            "flags": sorted({number for start, end, number in uses if start <= a and b <= end}),
        }
        for a, b in pairwise(cuts)
    ]


def build_flags(analysis: Analysis, original: str, saved: MaskResult) -> list[dict[str, Any]]:
    rules = {rule.rule_id: rule for rule in analysis.rules}
    flags = []
    for number, flag in enumerate(analysis.result.flags, start=1):
        rule, first = rules[flag.rule_id], flag.positions[0]
        flags.append(
            {
                "number": number,  # the segments use this
                "rule_id": rule.rule_id,
                "title": rule.title,
                "description": rule.description,
                "severity": flag.severity,
                # Cut from the original, so "Mr. Hayes" does not become "Mr. Daniel Hayes".
                "passage": original[first.original_start : first.original_end],
                "reason": unmask_text(flag.reason, saved.mapping),
                "reason_written_by": "AI",
            }
        )
    return flags


def original_text(start: int, end: int, original: str, saved: MaskResult) -> str:
    """Cut from the original document. start and end are in the masked text."""
    place = make_position(start, end, saved.spans)
    return original[place.original_start : place.original_end]


def build_disclosures(
    result: DisclosureResult, original: str, saved: MaskResult
) -> dict[str, Any]:
    required = {d.disclosure_id: d for d in result.required}

    def describe(disclosure_id: str) -> dict[str, Any]:
        d = required[disclosure_id]
        return {"disclosure_id": d.disclosure_id, "title": d.title, "description": d.description}

    if not result.checked:
        message = summarize_disclosures(result)
    elif not result.required:
        message = "This type of document needs no disclosures."
    else:
        message = None
    return {
        "checked": result.checked,
        "message": message,
        "missing": [
            {
                **describe(m.disclosure_id),
                "example": required[m.disclosure_id].examples[0],
                "severity": m.severity,
                "message": NOT_PROVEN if m.quote_failed else NOT_FOUND,
                "closest_text": original_text(m.start, m.end, original, saved),
                "distance": m.distance,
            }
            for m in result.missing
        ],
        "found": [
            {
                **describe(f.disclosure_id),
                "quote": original_text(f.start, f.end, original, saved),
            }
            for f in result.found
        ],
        # Named, so the officer knows what to look for.
        "not_checked": [] if result.checked else [describe(i) for i in required],
    }


def sections_to_read(
    analysis: Analysis, original: str, saved: MaskResult
) -> list[dict[str, Any]]:
    """List the sections the officer must read, why, and how to find them."""
    found = []
    for number, section in enumerate(analysis.result.sections, start=1):
        if not needs_reading(section):
            continue
        messages = []
        if section.problem:
            messages.append(f"This section was {section.status}. {MESSAGES[section.problem]}")
        if removed := removed_flags(section):
            messages.append(removed_message(removed, "this section"))
        words = " ".join(original_text(section.start, section.end, original, saved).split())
        found.append(
            {
                "section": number,
                "status": section.status,
                "starts_with": words[:START_CHARS] + ("..." if len(words) > START_CHARS else ""),
                "message": " ".join(messages),
            }
        )
    return found


def build_list_item(record: Record) -> dict[str, Any]:
    state = analysis_state(record.analysis)
    checked = state in (COMPLETE, INCOMPLETE)
    return {
        "document_id": record.document_id,
        "filename": record.filename,
        "document_type": record.document_type,
        "uploaded_at": record.uploaded_at,
        "status": record.status,
        "analysis": state,
        "analysis_text": analysis_text(record.analysis),
        # Not 0 if nothing was checked, because 0 looks like a clean document.
        "number_of_flags": len(record.analysis.result.flags) if checked else None,
        "number_of_missing_disclosures": (
            len(record.analysis.disclosures.missing)
            if record.analysis and record.analysis.disclosures.checked
            else None
        ),
        "summary": summarize(record.analysis),
        "approval": approval(record),
    }


def build_review(record: Record, saved: MaskResult) -> dict[str, Any]:
    original = restore_text(saved.masked_text, saved.spans)
    analysis = record.analysis
    decision = None
    if record.decision:
        decision = {
            "decision": record.decision,
            "officer": record.officer,
            "note": record.note,
            "decided_at": record.decided_at,
            "analysis_was_complete": record.analysis_was_complete,
        }
    return {
        **build_list_item(record),
        "text_warnings": warnings_for(original),
        "analysed_at": record.analysed_at,
        "decision": decision,
        "sections_to_read": sections_to_read(analysis, original, saved) if analysis else [],
        "flags": build_flags(analysis, original, saved) if analysis else [],
        "disclosures": (
            build_disclosures(analysis.disclosures, original, saved) if analysis else None
        ),
        "segments": build_segments(original, analysis.result.flags if analysis else []),
    }
