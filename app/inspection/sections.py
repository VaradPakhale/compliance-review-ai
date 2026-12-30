"""Split masked text into sections of whole paragraphs."""

import re
from dataclasses import dataclass, field

# Grouping short paragraphs up to this size saves API calls.
MAX_CHARS = 1200
BLANK_LINE = re.compile(r"\n\s*\n")


@dataclass(frozen=True)
class Section:
    """An exact slice of the masked text, so an AI quote can be traced back to it."""

    start: int
    text: str = field(repr=False)

    @property
    def end(self) -> int:
        return self.start + len(self.text)


def find_paragraphs(text: str) -> list[tuple[int, int]]:
    """Return the (start, end) of each paragraph that is not empty."""
    paragraphs = []
    start = 0
    for gap in BLANK_LINE.finditer(text):
        paragraphs.append((start, gap.start()))
        start = gap.end()
    paragraphs.append((start, len(text)))
    return [(a, b) for a, b in paragraphs if text[a:b].strip()]


def split_sections(text: str, max_chars: int = MAX_CHARS) -> list[Section]:
    """Group paragraphs in order. A paragraph over max_chars stays whole, on its own."""
    groups: list[tuple[int, int]] = []
    for start, end in find_paragraphs(text):
        if groups and end - groups[-1][0] <= max_chars:
            groups[-1] = (groups[-1][0], end)
        else:
            groups.append((start, end))
    return [Section(start, text[start:end]) for start, end in groups]
