"""Replace PII with tokens such as [CLIENT_1], and put it back again.

PII is searched in a cleaned copy (see cleaning.py). Everything outside the PII stays
exactly as it was written, and spans always point into the original text.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from app.masking.cleaning import CleanText, clean
from app.masking.detector import (
    NAME_ENDINGS,
    Span,
    clean_known_names,
    detect,
    find_value,
    merge_overlaps,
    name_words,
    surname,
    value_key,
)

TOKEN_PREFIX = {
    "PERSON": "CLIENT",
    "SSN": "SSN",
    "ACCOUNT": "ACCOUNT",
    "ADDRESS": "ADDRESS",
    "EMAIL": "EMAIL",
    "PHONE": "PHONE",
    "AMOUNT": "AMOUNT",
    "CARD": "CARD",
    "DOB": "DOB",
}
# Matches a whole token including "]", so [CLIENT_1] can never match in [CLIENT_10].
# At most 4 digits, or a document could hide a real number: [SSN_912447086].
TOKEN = re.compile(rf"\[(?:{'|'.join(TOKEN_PREFIX.values())})_[0-9]{{1,4}}\]")


@dataclass(frozen=True)
class MaskedSpan:
    """Where one value was, and where its token is now."""

    start: int
    end: int
    masked_start: int
    masked_end: int
    type: str
    token: str
    original: str = field(repr=False)  # raw PII: keep it out of logs and tracebacks


@dataclass(frozen=True)
class SavedValue:
    """One way a value was written, cleaned. "Daniel Hayes" and "Hayes" can share a token."""

    type: str
    value: str = field(repr=False)
    token: str


@dataclass(frozen=True)
class MaskResult:
    masked_text: str
    mapping: dict[str, str] = field(repr=False)  # token -> real value, cleaned
    spans: list[MaskedSpan]
    values: list[SavedValue]  # every written form, for later sections and the guard
    reserved: list[str]  # token-like text that was already in the document
    known_names: list[str] = field(repr=False)


def could_be_same_person(a: str, b: str) -> bool:
    """'Daniel Hayes', 'Daniel J. Hayes' and 'Daniel James Hayes' could be one person."""

    def split(name: str) -> tuple[str, str, list[str], str]:
        words, last = name_words(name.lower()), surname(name.lower())
        middle = words[1 : len(words) - len(last.split())]
        # "Hayes" and "Hayes Jr." may be father and son, so an ending must match.
        ending = name.lower().split()[-1].strip(".,")
        return words[0], last, middle, ending if ending in NAME_ENDINGS else ""

    first_a, last_a, middle_a, ending_a = split(a)
    first_b, last_b, middle_b, ending_b = split(b)
    middles_fit = (
        not middle_a
        or not middle_b
        or (
            len(middle_a) == len(middle_b)
            and all(x.startswith(y) or y.startswith(x) for x, y in zip(middle_a, middle_b))
        )
    )
    return (first_a, last_a, ending_a) == (first_b, last_b, ending_b) and middles_fit


def find_full_names(all_names: list[str]) -> dict[str, tuple[str, str]]:
    """Return {name key: (client key, name to store)} for names of two or more words."""
    names: dict[str, str] = {}
    for value in all_names:
        # surname() differs from the whole name only if there is a first name too.
        if surname(value) != " ".join(name_words(value)):
            names.setdefault(value_key("PERSON", value), value)

    clients = {}
    for key, name in names.items():
        first, last = name_words(name.lower())[0], surname(name.lower())
        # Everyone with this first name and surname, whatever the middle name.
        group = [
            n for n in names.values()
            if name_words(n.lower())[0] == first and surname(n.lower()) == last
        ]
        # "Daniel J.", "Daniel K." and "Daniel" Hayes: we cannot tell who the last one
        # is, so nobody in the group is joined.
        if all(could_be_same_person(a, b) for a in group for b in group):
            clients[key] = (value_key("PERSON", group[0]), group[0])
        else:
            clients[key] = (key, name)
    return clients


def resolve_person(value: str, full_names: dict[str, tuple[str, str]]) -> tuple[str, str]:
    """Return (client key, name to store) for a person mention.

    A lone first name or surname is linked to a client only if exactly one fits.
    With two possible clients we do not guess: the mention keeps its own key.
    """
    key = value_key("PERSON", value)
    if key in full_names:
        return full_names[key]
    matches = {
        client
        for full_key, client in full_names.items()
        if key in (name_words(full_key)[0], name_words(full_key)[-1], surname(full_key))
    }
    return matches.pop() if len(matches) == 1 else (key, value)


def cut_out(text: str, span: Span, holes: list[Span]) -> list[Span]:
    """Return the parts of span that lie outside the holes."""
    parts = []
    start = span.start
    for hole in holes:
        if hole.start < span.end and hole.end > start:
            parts.append((start, hole.start))
            start = hole.end
    parts.append((start, span.end))
    return [
        Span(a, b, span.type) for a, b in parts if a < b and re.search(r"\w", text[a:b])
    ]


def next_token(prefix: str, taken: set[str]) -> str:
    number = 1
    while f"[{prefix}_{number}]" in taken:
        number += 1
    return f"[{prefix}_{number}]"


def find_every_use(
    cleaned: CleanText, known_names: list[str], saved: list[SavedValue], holes: list[Span]
) -> list[Span]:
    """Detect PII, then find every other use of each value, even inside a company name.

    detect() alone may mask "$500" in one sentence and leave it visible in another.
    Then the gateway's final guard would block the whole document.
    """
    text = cleaned.text
    spans = detect(text, known_names)
    values = {(v.type, v.value) for v in saved}
    while True:
        spans += [use for value in values for use in find_value(text, *value)]
        spans = [Span(*cleaned.widen(s.start, s.end), s.type) for s in spans]
        spans = [part for s in merge_overlaps(spans) for part in cut_out(text, s, holes)]
        # Merging can create a longer value, so repeat until nothing new appears.
        found = {(s.type, text[s.start : s.end]) for s in spans}
        if found <= values:
            return spans
        values |= found


def mask_text(
    text: str, known_names: Iterable[str] = (), earlier: MaskResult | None = None
) -> MaskResult:
    """Mask all PII. known_names are client names the officer entered at upload.

    For a later section of the same document, pass the document's saved result as
    `earlier`. Values seen before keep their token. The returned mapping, values and
    reserved tokens then cover the whole document, but text and spans only this section.
    """
    known_names = clean_known_names(known_names) + (earlier.known_names if earlier else [])
    mapping = dict(earlier.mapping) if earlier else {}
    values = list(earlier.values) if earlier else []

    # Leave all token-like text alone. A token we issued is in the mapping. Any other
    # was written in the document: reserve it, so we never issue the same one.
    cleaned = clean(text)
    existing = [Span(*m.span(), "TOKEN") for m in TOKEN.finditer(cleaned.text)]
    in_text = {cleaned.text[t.start : t.end] for t in existing}
    reserved = (set(earlier.reserved) if earlier else set()) | (in_text - set(mapping))

    detected = find_every_use(cleaned, known_names, values, existing)
    # Earlier names come first, so a client keeps the identity they already have.
    names = [v.value for v in values if v.type == "PERSON"]
    names += [cleaned.text[s.start : s.end] for s in detected if s.type == "PERSON"]
    full_names = find_full_names(names + known_names)

    # (type, key) -> token, for every written form seen so far
    tokens = {(v.type, value_key(v.type, v.value)): v.token for v in values}
    spans: list[MaskedSpan] = []
    parts: list[str] = []
    position = 0  # how far we have read in the original
    masked_length = 0  # how much masked text we have written

    for s in detected:
        value = cleaned.text[s.start : s.end]
        start, end = cleaned.in_original(s.start, s.end)
        written = (s.type, value_key(s.type, value))
        if written in tokens:
            token = tokens[written]
        else:
            key, stored = written[1], value
            if s.type == "PERSON":
                key, stored = resolve_person(value, full_names)
            token = tokens.get((s.type, key))
            if token is None:
                token = next_token(TOKEN_PREFIX[s.type], reserved | set(mapping))
                mapping[token] = stored
                tokens[(s.type, key)] = token
                values.append(SavedValue(s.type, stored, token))
            tokens[written] = token
        saved = SavedValue(s.type, value, token)
        if saved not in values:
            values.append(saved)

        before = text[position:start]
        parts += [before, token]
        masked_start = masked_length + len(before)
        masked_length = masked_start + len(token)
        spans.append(
            MaskedSpan(start, end, masked_start, masked_length, s.type, token, text[start:end])
        )
        position = end

    parts.append(text[position:])
    return MaskResult("".join(parts), mapping, spans, values, sorted(reserved), known_names)


def restore_text(masked_text: str, spans: list[MaskedSpan]) -> str:
    """Rebuild the exact original document from the masked text and its spans."""
    parts = []
    position = 0
    for s in spans:
        parts += [masked_text[position : s.masked_start], s.original]
        position = s.masked_end
    parts.append(masked_text[position:])
    return "".join(parts)


def unmask_text(text: str, mapping: dict[str, str]) -> str:
    """Replace tokens in any text, such as an AI quote. Unknown tokens stay as they are.

    This is for display. "Mr. [CLIENT_1]" becomes "Mr. Daniel Hayes" even if the
    document said "Mr. Hayes". For the exact original wording, use the spans.
    """
    return TOKEN.sub(lambda match: mapping.get(match.group(), match.group()), text)
