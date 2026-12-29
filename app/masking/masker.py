"""Replace PII with tokens such as [CLIENT_1], and put it back again."""

import re
from dataclasses import dataclass, field

from app.masking.detector import Span, detect, name_words, surname

TOKEN_PREFIX = {
    "PERSON": "CLIENT",
    "SSN": "SSN",
    "ACCOUNT": "ACCOUNT",
    "ADDRESS": "ADDRESS",
    "EMAIL": "EMAIL",
    "PHONE": "PHONE",
    "AMOUNT": "AMOUNT",
}
# Matches a whole token including "]", so [CLIENT_1] can never match in [CLIENT_10].
TOKEN = re.compile(rf"\[(?:{'|'.join(TOKEN_PREFIX.values())})_\d+\]")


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
class MaskResult:
    masked_text: str
    mapping: dict[str, str] = field(repr=False)  # token -> raw value
    spans: list[MaskedSpan]


def value_key(kind: str, value: str) -> str:
    """Return the same key for the same value written in different ways."""
    if kind in ("SSN", "ACCOUNT", "PHONE"):
        return re.sub(r"[^a-z0-9]", "", value.lower())  # ignore dashes, spaces and "#"
    return " ".join(value.lower().split())


def find_full_names(text: str, spans: list[Span]) -> dict[str, str]:
    """Return {key: name as first written} for every name of two or more words."""
    names: dict[str, str] = {}
    for s in spans:
        value = text[s.start : s.end]
        # surname() differs from the whole name only if there is a first name too.
        if s.type == "PERSON" and surname(value) != " ".join(name_words(value)):
            names.setdefault(value_key("PERSON", value), value)
    return names


def resolve_person(value: str, full_names: dict[str, str]) -> tuple[str, str]:
    """Return (key, value to store) for a person mention.

    A lone first name or surname is linked to a client only if exactly one fits.
    With two possible clients we do not guess: the mention keeps its own key.
    """
    key = value_key("PERSON", value)
    if key in full_names:
        return key, full_names[key]
    matches = []
    for full_key, full_name in full_names.items():
        words = name_words(full_name.lower())
        if key in (words[0], words[-1], surname(full_name).lower()):
            matches.append((full_key, full_name))
    return matches[0] if len(matches) == 1 else (key, value)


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


def mask_text(text: str) -> MaskResult:
    # Text that already looks like a token is not ours. Leave it alone and never
    # hand out the same token, so unmasking cannot confuse the two.
    literal_tokens = [Span(*m.span(), "LITERAL") for m in TOKEN.finditer(text)]
    reserved = {text[t.start : t.end] for t in literal_tokens}
    detected = [part for s in detect(text) for part in cut_out(text, s, literal_tokens)]
    full_names = find_full_names(text, detected)

    tokens: dict[tuple[str, str], str] = {}  # (type, key) -> token
    counts: dict[str, int] = {}
    mapping: dict[str, str] = {}
    spans: list[MaskedSpan] = []
    parts: list[str] = []
    position = 0  # how far we have read in the original
    masked_length = 0  # how much masked text we have written

    for s in detected:
        original = text[s.start : s.end]
        if s.type == "PERSON":
            key, stored = resolve_person(original, full_names)
        else:
            key, stored = value_key(s.type, original), original

        if (s.type, key) not in tokens:
            prefix = TOKEN_PREFIX[s.type]
            while True:
                counts[prefix] = counts.get(prefix, 0) + 1
                token = f"[{prefix}_{counts[prefix]}]"
                if token not in reserved:
                    break
            tokens[(s.type, key)] = token
            mapping[token] = stored
        token = tokens[(s.type, key)]

        before = text[position : s.start]
        parts += [before, token]
        masked_start = masked_length + len(before)
        masked_length = masked_start + len(token)
        spans.append(
            MaskedSpan(s.start, s.end, masked_start, masked_length, s.type, token, original)
        )
        position = s.end

    parts.append(text[position:])
    return MaskResult("".join(parts), mapping, spans)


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
