"""The anti-hallucination check. A flag is kept only if its quote and rule are real.

Discarded flags are counted by reason code. Their text is never logged or returned.
"""

import re
from collections import Counter
from collections.abc import Iterable

from pydantic import BaseModel, ConfigDict

from app.inspection.rules import Rule, Severity
from app.inspection.sections import Section
from app.masking.masker import TOKEN, MaskedSpan

UNKNOWN_RULE = "UNKNOWN_RULE"
NOT_VERBATIM = "NOT_VERBATIM"
TOO_SHORT = "TOO_SHORT"
DUPLICATE = "DUPLICATE"

MIN_WORDS = 2
# "don't" and "1.5" are one word. "risk-free" is two.
WORD = re.compile(r"\w+(?:['’]\w+|(?<=\d)[.,](?=\d)\w+)*")


class AIFlag(BaseModel):
    # What the AI must return. Extra fields, such as "status", are rejected.
    # A comment and not a docstring, because a docstring would be sent in the schema.
    model_config = ConfigDict(extra="forbid", strict=True)

    passage: str
    rule_id: str
    reason: str
    severity: Severity


class Position(BaseModel):
    """The same passage in the masked text and in the original document."""

    model_config = ConfigDict(frozen=True)

    masked_start: int
    masked_end: int
    original_start: int
    original_end: int


class Flag(BaseModel):
    """A checked flag. The passage and reason are still masked."""

    model_config = ConfigDict(frozen=True)

    rule_id: str
    severity: Severity
    reason: str  # written by the AI and not checked
    passage: str
    positions: tuple[Position, ...]


def cover_whole(start: int, end: int, blocks: Iterable[tuple[int, int]]) -> tuple[int, int]:
    """Widen start and end if they fall inside a block, such as a token."""
    for a, b in blocks:
        if a < start < b:
            start = a
        if a < end < b:
            end = b
    return start, end


def shift(position: int, ends: Iterable[tuple[int, int]]) -> int:
    """Move a position from one text to the other.

    ends holds each masked value's (end here, end there). Between values both texts are
    the same, so the distance from the last value before the position stays the same.
    """
    moved = position
    for here, there in ends:
        if here > position:
            break
        moved = position + there - here
    return moved


def make_position(start: int, end: int, spans: list[MaskedSpan]) -> Position:
    """start and end are in the masked text."""
    start, end = cover_whole(start, end, [(s.masked_start, s.masked_end) for s in spans])
    ends = [(s.masked_end, s.end) for s in spans]
    return Position(
        masked_start=start,
        masked_end=end,
        original_start=shift(start, ends),
        original_end=shift(end, ends),
    )


def cuts_a_word(text: str, start: int, end: int) -> bool:
    """Without this, "safe for all" would be found inside "unsafe for all"."""
    return any(
        w.start() < start < w.end() or w.start() < end < w.end() for w in WORD.finditer(text)
    )


def find_positions(passage: str, section: Section, spans: list[MaskedSpan]) -> list[Position]:
    """Find every exact use of the passage in the section."""
    positions = []
    at = section.text.find(passage)
    while at != -1:
        start = section.start + at
        # Widen first: a quote that starts inside a token is allowed.
        position = make_position(start, start + len(passage), spans)
        if cuts_a_word(
            section.text, position.masked_start - section.start, position.masked_end - section.start
        ):
            at = section.text.find(passage, at + 1)
        else:
            positions.append(position)
            at = section.text.find(passage, at + len(passage))
    return positions


def count_words(text: str) -> int:
    """Count words, leaving out tokens. "[CLIENT_1] signed" has one."""
    return len(WORD.findall(TOKEN.sub(" ", text)))


def check_quote(
    passage: str, section: Section, spans: list[MaskedSpan]
) -> tuple[list[Position], str | None]:
    """The exact-quote check. Return (every place it is used, None) or ([], reason code)."""
    if not passage.strip():
        return [], TOO_SHORT
    positions = find_positions(passage, section, spans)
    if not positions:
        return [], NOT_VERBATIM
    # Count in the widened text, so half a token is not mistaken for a word.
    first = positions[0]
    covered = section.text[first.masked_start - section.start : first.masked_end - section.start]
    if count_words(covered) < MIN_WORDS:
        return [], TOO_SHORT
    return positions, None


def validate(
    ai_flags: list[AIFlag], section: Section, rules: list[Rule], spans: list[MaskedSpan]
) -> tuple[list[Flag], Counter[str]]:
    """Return (flags to keep, number discarded per reason code).

    rules are the ones given to the AI for this section. spans cover the whole document.
    """
    given = {rule.rule_id: rule for rule in rules}
    kept: list[Flag] = []
    discarded: Counter[str] = Counter()
    seen = set()

    for flag in ai_flags:
        rule = given.get(flag.rule_id)
        if rule is None:
            discarded[UNKNOWN_RULE] += 1
            continue
        positions, refused = check_quote(flag.passage, section, spans)
        if refused:
            discarded[refused] += 1
            continue
        key = (rule.rule_id, tuple(positions))
        if key in seen:
            discarded[DUPLICATE] += 1
            continue
        seen.add(key)
        kept.append(
            Flag(
                rule_id=rule.rule_id,
                severity=rule.severity,  # from the rule, never from the AI
                reason=" ".join(flag.reason.split()),  # keep it on one line
                passage=flag.passage,
                positions=tuple(positions),
            )
        )
    return kept, discarded
