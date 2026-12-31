"""How the review data is built from an analysis."""

import pytest

from app.absence.result import DisclosureResult
from app.api.review import (
    analysis_state,
    analysis_text,
    build_segments,
    sections_to_read,
    summarize,
)
from app.api.store import Analysis
from app.inspection.result import InspectionResult, SectionResult
from app.inspection.validator import Flag, Position
from app.masking.masker import mask_text


def flag(*places):
    positions = tuple(
        Position(masked_start=a, masked_end=b, original_start=a, original_end=b) for a, b in places
    )
    return Flag(rule_id="R", severity="LOW", reason="r", passage="p", positions=positions)


def section(status="checked", problem=None, start=0, end=5, **discarded):
    return SectionResult(start=start, end=end, status=status, problem=problem, discarded=discarded)


NOTHING_REQUIRED = DisclosureResult(document_type="OTHER")


def analysis(*sections, flags=(), problem=None, disclosures=NOTHING_REQUIRED):
    result = InspectionResult(
        document_id="d", flags=list(flags), sections=list(sections), problem=problem
    )
    return Analysis(result=result, rules=[], disclosures=disclosures)


@pytest.mark.parametrize(
    "flags, expected",
    [
        ([], [("abcdefghij", [])]),
        ([flag((0, 10))], [("abcdefghij", [1])]),
        # partly overlapping
        ([flag((2, 6)), flag((4, 8))],
         [("ab", []), ("cd", [1]), ("ef", [1, 2]), ("gh", [2]), ("ij", [])]),
        # one inside the other
        ([flag((1, 9)), flag((3, 5))],
         [("a", []), ("bc", [1]), ("de", [1, 2]), ("fghi", [1]), ("j", [])]),
        # the same text, two rules
        ([flag((0, 3)), flag((0, 3))], [("abc", [1, 2]), ("defghij", [])]),
        # touching, and one flag used in two places
        ([flag((0, 2), (4, 6)), flag((2, 4))],
         [("ab", [1]), ("cd", [2]), ("ef", [1]), ("ghij", [])]),
    ],
)
def test_segments(flags, expected):
    segments = build_segments("abcdefghij", flags)
    assert [(s["text"], s["flags"]) for s in segments] == expected
    assert "".join(s["text"] for s in segments) == "abcdefghij"


NOT_CHECKED = section("not checked", "AI_UNAVAILABLE")
PARTLY = section("partly checked", "BAD_FLAG")


@pytest.mark.parametrize(
    "given, state",
    [
        (None, "not analysed"),
        (analysis(section()), "complete"),
        (analysis(section(), NOT_CHECKED), "incomplete"),
        (analysis(PARTLY), "incomplete"),
        (analysis(NOT_CHECKED, NOT_CHECKED), "not checked"),
        (analysis(problem="INTERNAL_ERROR"), "not checked"),
        (analysis(), "not checked"),
    ],
)
def test_no_violations_is_only_said_for_a_full_check(given, state):
    assert analysis_state(given) == state
    assert ("No violations found" in summarize(given)) == (state == "complete")


def test_the_summary_counts_removed_flags():
    one = analysis(section(NOT_VERBATIM=1))
    assert summarize(one) == (
        "1 AI flag could not be verified and was removed. Please read section 1 yourself."
    )
    several = analysis(
        section(NOT_VERBATIM=1, TOO_SHORT=1), section(), section(UNKNOWN_RULE=1), flags=[flag((0, 1))]
    )
    assert summarize(several) == (
        "1 possible violation found. 3 AI flags could not be verified and were removed. "
        "Please read sections 1, 3 yourself."
    )


def test_a_duplicate_is_not_reported_as_unverified():
    result = analysis(section(DUPLICATE=1), flags=[flag((0, 1))])
    assert summarize(result) == "1 possible violation found."
    assert sections_to_read(result, "Hello", mask_text("Hello")) == []


def test_the_summary_says_how_much_was_not_checked():
    text = summarize(analysis(section(), NOT_CHECKED, PARTLY))
    assert text.startswith("The analysis is incomplete: 2 of 3 sections were not fully checked.")
    assert summarize(analysis(NOT_CHECKED, NOT_CHECKED)) == (
        "The document was not checked. "
        "The AI service is not available right now. Try again later."
    )


@pytest.mark.parametrize(
    "given, text",
    [
        (None, "not analysed"),
        (analysis(section()), "complete"),
        (analysis(section(DUPLICATE=1)), "complete"),
        (analysis(section(NOT_VERBATIM=2), section()), "complete, 1 section still needs reading"),
        (analysis(section(TOO_SHORT=1), section(UNKNOWN_RULE=1)),
         "complete, 2 sections still need reading"),
        (analysis(section(NOT_VERBATIM=1), NOT_CHECKED), "incomplete, 2 sections still need reading"),
        (analysis(NOT_CHECKED), "not checked"),
    ],
)
def test_the_list_says_when_sections_still_need_reading(given, text):
    assert analysis_text(given) == text


def test_unchecked_disclosures_make_the_analysis_incomplete():
    failed = DisclosureResult(document_type="NEWSLETTER", problem="AI_UNAVAILABLE")
    given = analysis(section(), disclosures=failed)
    assert analysis_state(given) == analysis_text(given) == "incomplete"
    assert "The required disclosures were not checked." in summarize(given)
    # The sections were all checked, so the summary must not say that they were not.
    assert "sections" not in summarize(given)


def test_sections_to_read_start_with_the_original_words():
    text = "Hello.\n\nNadia Voss, SSN: 912-44-7086, signed\nthe form."
    saved = mask_text(text, ["Nadia Voss"])
    start = saved.masked_text.index("[CLIENT_1]")
    second = section(
        "partly checked", "BAD_FLAG", start=start, end=len(saved.masked_text), NOT_VERBATIM=2
    )
    [found] = sections_to_read(analysis(section(), second), text, saved)
    assert found["section"] == 2
    assert found["starts_with"] == "Nadia Voss, SSN: 912-44-7086, signed the form."
    assert "This section was partly checked." in found["message"]
    assert "2 AI flags could not be verified" in found["message"]
