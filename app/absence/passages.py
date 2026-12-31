"""Split masked text into sentences, and find the ones closest to a disclosure."""

import re
from math import sqrt, sumprod

from app.inspection.sections import Section, find_paragraphs

# The space after ".", "!" or "?" ends a sentence, but not after a title such as "Mr.".
SENTENCE_END = re.compile(r"(?<!\bMr\.)(?<!\bMrs\.)(?<!\bMs\.)(?<!\bDr\.)(?<=[.!?])[\"'”’)]*\s+")


def split_passages(text: str) -> list[Section]:
    """Return exact slices of the text. A repeated sentence is returned once."""
    passages: dict[str, Section] = {}
    for start, end in find_paragraphs(text):
        cuts = [start, *(m.end() for m in SENTENCE_END.finditer(text, start, end)), end]
        for a, b in zip(cuts, cuts[1:]):
            passage = text[a:b].strip()
            if passage:
                at = a + text[a:b].index(passage)
                passages.setdefault(passage, Section(at, passage))
    return list(passages.values())


def distance(a: list[float], b: list[float]) -> float:
    """Cosine distance: 0 for the same direction, 1 for unrelated, 2 for opposite vectors.

    Opposite sentences are NOT far apart. "Past performance guarantees future results"
    uses the same words as the real disclosure, so its distance is small.
    """
    similarity = sumprod(a, b) / sqrt(sumprod(a, a) * sumprod(b, b))
    return round(max(0.0, 1 - similarity), 4)
