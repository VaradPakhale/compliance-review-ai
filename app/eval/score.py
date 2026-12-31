"""Compare results with the answer key. No AI is used here."""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field

from app.absence.disclosures import Disclosure
from app.absence.result import DisclosureResult
from app.dev.inspect_samples import Expected, mask_expected, matches
from app.eval.documents import Document
from app.inspection.result import InspectionResult
from app.inspection.validator import Flag
from app.masking.masker import MaskResult

FOUND = "found"
MISSED = "missed"
FALSE_POSITIVE = "false positive"
UNCHECKED = "unchecked"  # planted, but the AI never answered. Left out of every percentage.

VIOLATION = "violation"
DISCLOSURE = "disclosure"  # the positive case is "missing"


@dataclass(frozen=True)
class Item:
    """One outcome. All text is masked."""

    kind: str
    id: str
    outcome: str
    text: str
    reason: str = ""  # written by the AI, for a false positive
    not_proven: bool = False  # the AI said "present", but its quote failed the check
    hidden_text: bool = False  # the masker hid public text that may have mattered


@dataclass(frozen=True)
class Score:
    """The outcomes of one document."""

    document: Document
    label: str  # the file name without client names
    items: list[Item]
    sections: int
    unchecked_sections: int
    disclosures_checked: bool
    discarded: Counter[str]
    hidden: list[str] = field(default_factory=list)  # public terms that the masker hid

    @property
    def fully_checked(self) -> bool:
        return self.sections > 0 and not self.unchecked_sections and self.disclosures_checked

    @property
    def clean(self) -> bool:
        return not self.document.answer["violations"]

    @property
    def false_alarm(self) -> bool:
        return self.clean and any(
            i.kind == VIOLATION and i.outcome == FALSE_POSITIVE for i in self.items
        )


@dataclass(frozen=True)
class Counts:
    found: int = 0
    missed: int = 0
    false_positives: int = 0
    unchecked: int = 0
    not_proven: int = 0  # already inside missed or false_positives

    @property
    def planted(self) -> int:
        return self.found + self.missed + self.unchecked

    @property
    def precision(self) -> float | None:
        """Of everything flagged, how much was right. None if nothing was flagged."""
        flagged = self.found + self.false_positives
        return self.found / flagged if flagged else None

    @property
    def recall(self) -> float | None:
        """Of everything planted and checked, how much was found. None if there was nothing."""
        checked = self.found + self.missed
        return self.found / checked if checked else None


def count(items: Iterable[Item]) -> Counts:
    items = list(items)
    outcomes = Counter(i.outcome for i in items)
    return Counts(
        found=outcomes[FOUND],
        missed=outcomes[MISSED],
        false_positives=outcomes[FALSE_POSITIVE],
        unchecked=outcomes[UNCHECKED],
        not_proven=sum(i.not_proven for i in items),
    )


def match(expected: list[Expected], flags: list[Flag]) -> dict[int, int]:
    """Pair each planted violation with at most one flag, and each flag with at most one.

    Same rule and overlapping text. If a flag is already taken, its owner moves to another
    flag if it can, so the result does not depend on the order of the flags.
    """
    owner: dict[int, int] = {}  # flag -> planted violation

    def place(e: int, tried: set[int]) -> bool:
        for f, flag in enumerate(flags):
            if f in tried or not matches(expected[e], flag):
                continue
            tried.add(f)
            if f not in owner or place(owner[f], tried):
                owner[f] = e
                return True
        return False

    for e in range(len(expected)):
        place(e, set())
    return {e: f for f, e in owner.items()}


def find_hidden(document: Document, saved: MaskResult) -> tuple[list[str], list[tuple[int, int]]]:
    """Find public terms that the masker hid: (the terms, their places in the masked text)."""
    terms, places = [], []
    for term in document.answer["must_not_mask"]:
        at = document.text.find(term)
        while at != -1:
            for s in saved.spans:
                if s.start < at + len(term) and s.end > at:
                    terms.append(term)
                    places.append((s.masked_start, s.masked_end))
            at = document.text.find(term, at + 1)
    return list(dict.fromkeys(terms)), places


def score_violations(
    document: Document, result: InspectionResult, saved: MaskResult, hidden: list[tuple[int, int]]
) -> list[Item]:
    expected = mask_expected(document.answer["violations"], document.text, saved)
    pairs = match(expected, result.flags)

    def touches_hidden(places: Iterable[tuple[int, int]]) -> bool:
        return any(a < end and b > start for a, b in hidden for start, end in places)

    items = []
    for number, planted in enumerate(expected):
        failed = any(
            s.status != "checked" and s.start < planted.end and s.end > planted.start
            for s in result.sections
        )
        if number in pairs:
            outcome = FOUND
        else:
            outcome = UNCHECKED if failed or not result.sections else MISSED
        place = [(planted.start, planted.end)]
        items.append(
            Item(VIOLATION, planted.rule_id, outcome, planted.passage,
                 hidden_text=touches_hidden(place))
        )  # fmt: skip
    for number, flag in enumerate(result.flags):
        if number not in pairs.values():
            places = [(p.masked_start, p.masked_end) for p in flag.positions]
            items.append(
                Item(VIOLATION, flag.rule_id, FALSE_POSITIVE, flag.passage, flag.reason,
                     hidden_text=touches_hidden(places))
            )  # fmt: skip
    return items


def score_disclosures(
    document: Document, required: list[Disclosure], result: DisclosureResult, hidden: bool
) -> list[Item]:
    """A failed quote is never correct: the AI claimed something it could not prove.

    hidden applies to the whole document, because the AI judges a disclosure from all of it.
    """
    missing = set(document.answer["missing_disclosures"])
    if not result.checked:
        return [
            Item(DISCLOSURE, d.disclosure_id, UNCHECKED, d.title)
            for d in required
            if d.disclosure_id in missing
        ]
    items = []
    for m in result.missing:
        if m.disclosure_id not in missing:
            outcome = FALSE_POSITIVE
        else:
            outcome = MISSED if m.quote_failed else FOUND
        items.append(
            Item(DISCLOSURE, m.disclosure_id, outcome, m.closest_text,
                 not_proven=m.quote_failed, hidden_text=hidden)
        )  # fmt: skip
    for f in result.found:
        if f.disclosure_id in missing:
            items.append(Item(DISCLOSURE, f.disclosure_id, MISSED, f.passage, hidden_text=hidden))
    return items


def score_document(
    document: Document,
    label: str,
    result: InspectionResult,
    disclosures: DisclosureResult,
    required: list[Disclosure],
    saved: MaskResult,
) -> Score:
    terms, places = find_hidden(document, saved)
    return Score(
        document=document,
        label=label,
        items=[
            *score_violations(document, result, saved, places),
            *score_disclosures(document, required, disclosures, bool(places)),
        ],
        sections=len(result.sections),
        unchecked_sections=sum(s.status != "checked" for s in result.sections),
        disclosures_checked=disclosures.checked,
        discarded=sum((Counter(s.discarded) for s in result.sections), Counter()),
        hidden=terms,
    )
