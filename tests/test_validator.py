"""The anti-hallucination check, on its own."""

import pytest

from app.inspection.rules import Rule
from app.inspection.sections import Section, split_sections
from app.inspection.validator import AIFlag, validate
from app.masking.masker import mask_text

RULES = [
    Rule(rule_id="R-1", title="One", description="First.", severity="CRITICAL"),
    Rule(rule_id="R-2", title="Two", description="Second.", severity="MEDIUM"),
]
SENTENCE = "We promise a safe 12% return."


def flag(passage, rule_id="R-1", severity="LOW", reason="Why."):
    return AIFlag(passage=passage, rule_id=rule_id, reason=reason, severity=severity)


def check(text, *flags):
    """Validate flags against a text without PII, sent as one section."""
    kept, discarded = validate(list(flags), Section(0, text), RULES, [])
    return kept, dict(discarded)


def check_pii(text, *passages):
    """Mask a one-section text. Return (masked text, kept flags, discarded)."""
    saved = mask_text(text)
    [section] = split_sections(saved.masked_text)
    kept, discarded = validate([flag(p) for p in passages], section, RULES, saved.spans)
    return saved.masked_text, kept, dict(discarded)


def originals(text, kept_flag):
    return [text[p.original_start : p.original_end] for p in kept_flag.positions]


# --- What is discarded ---


@pytest.mark.parametrize(
    "passage",
    [
        "We will double your money.",  # made up
        "We promise a safe 13% return.",  # one changed word
        "We promise a safe  12% return.",  # extra space
        "we promise a safe 12% return.",  # different case
        '"We promise a safe 12% return."',  # added quote marks
        "We promise a safe 12% return. ",  # added space at the end
    ],
)
def test_a_quote_that_is_not_word_for_word_is_discarded(passage):
    assert check(SENTENCE, flag(passage)) == ([], {"NOT_VERBATIM": 1})


def test_unknown_rule_is_discarded():
    assert check(SENTENCE, flag(SENTENCE, "R-9")) == ([], {"UNKNOWN_RULE": 1})


def test_a_quote_from_another_section_is_discarded():
    kept, discarded = validate([flag(SENTENCE)], Section(0, "Other text."), RULES, [])
    assert (kept, dict(discarded)) == ([], {"NOT_VERBATIM": 1})


@pytest.mark.parametrize("passage", ["", " ", "return", "12%", "return."])
def test_fewer_than_two_words_is_discarded(passage):
    assert check(f"{SENTENCE} ", flag(passage)) == ([], {"TOO_SHORT": 1})


@pytest.mark.parametrize("passage", ["zero risk", "risk-free", "100% safe", "We guarantee"])
def test_short_quotes_of_two_words_are_kept(passage):
    kept, discarded = check(f"Look: {passage} notes.", flag(passage))
    assert [f.passage for f in kept] == [passage]
    assert discarded == {}


def test_tokens_do_not_count_as_words():
    text = "Nadia Voss signed. Nadia Voss will win."
    masked, kept, discarded = check_pii(
        text, "[CLIENT_1]", "[CLIENT_1] signed", "CLIENT_1] signed", "[CLIENT_1] will win"
    )
    assert masked == "[CLIENT_1] signed. [CLIENT_1] will win."
    assert [f.passage for f in kept] == ["[CLIENT_1] will win"]
    assert discarded == {"TOO_SHORT": 3}


@pytest.mark.parametrize(
    "text, passage",
    [
        ("It is unsafe for all buyers.", "safe for all"),
        ("It is safe for allergic buyers.", "safe for all"),
        ("It pays a 1.5% return.", "5% return"),
        ("It costs only $5,000 now.", "costs only $5"),
    ],
)
def test_a_quote_cannot_start_or_end_inside_a_word(text, passage):
    assert check(text, flag(passage)) == ([], {"NOT_VERBATIM": 1})


def test_only_the_whole_word_use_is_returned():
    [kept], _ = check("Unsafe for all. It is safe for all.", flag("safe for all"))
    assert [p.masked_start for p in kept.positions] == [22]


# --- Severity, reason, duplicates ---


def test_severity_comes_from_the_rule():
    kept, _ = check(SENTENCE, flag(SENTENCE, "R-1", "LOW"), flag(SENTENCE, "R-2", "CRITICAL"))
    assert [(f.rule_id, f.severity) for f in kept] == [("R-1", "CRITICAL"), ("R-2", "MEDIUM")]


def test_reason_is_put_on_one_line():
    [kept], _ = check(SENTENCE, flag(SENTENCE, reason="Bad\n\n promise. "))
    assert kept.reason == "Bad promise."


def test_duplicates_are_removed():
    kept, discarded = check(SENTENCE, flag(SENTENCE), flag(SENTENCE, reason="Again."))
    assert len(kept) == 1
    assert discarded == {"DUPLICATE": 1}


# --- Positions ---


def test_every_use_of_a_repeated_passage_is_returned():
    text = "Nadia Voss: zero risk here.\n\nOmar Haddad: zero risk here."
    masked, [kept], _ = check_pii(text, "zero risk here.")
    assert len(kept.positions) == 2
    assert originals(text, kept) == ["zero risk here."] * 2
    assert [masked[p.masked_start : p.masked_end] for p in kept.positions] == ["zero risk here."] * 2


def test_positions_count_from_the_document_and_not_the_section():
    text = "Nadia Voss signed.\n\nWe promise Omar Haddad a win."
    saved = mask_text(text)
    section = split_sections(saved.masked_text, max_chars=5)[1]
    [kept], _ = validate([flag(section.text)], section, RULES, saved.spans)
    assert kept.positions[0].masked_start == section.start > 0
    assert originals(text, kept) == ["We promise Omar Haddad a win."]


@pytest.mark.parametrize(
    "passage, masked_part, original_part",
    [
        ("[CLIENT_1] will surely win", "[CLIENT_1] will surely win", "Nadia Voss will surely win"),
        ("IENT_1] will surely win", "[CLIENT_1] will surely win", "Nadia Voss will surely win"),
        ("We think [CLIE", "We think [CLIENT_1]", "We think Nadia Voss"),
        ("We think [CLIENT_1]", "We think [CLIENT_1]", "We think Nadia Voss"),
        ("will surely win", "will surely win", "will surely win"),
    ],
)
def test_a_token_at_the_edge_is_covered_whole(passage, masked_part, original_part):
    text = "We think Nadia Voss will surely win."
    masked, [kept], _ = check_pii(text, passage)
    [p] = kept.positions
    assert masked[p.masked_start : p.masked_end] == masked_part
    assert originals(text, kept) == [original_part]
