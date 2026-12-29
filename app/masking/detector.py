"""Find PII in a document and return clean, non-overlapping spans.

Order of work in detect():
  1. Presidio finds people, emails, phones and SSNs.
  2. Our own regexes add accounts, addresses and names after a title.
  3. Company names are removed from the people list.
  4. Every later use of a known name or number is added.
  5. Dollar amounts are added only when they look tied to a client.
  6. Overlaps are merged.

When unsure we mask: hiding too much is safer than leaking.
"""

import logging
import re
from dataclasses import dataclass
from functools import lru_cache

from presidio_analyzer import AnalyzerEngine

# At DEBUG level Presidio logs words from the document, which could be PII.
logging.getLogger("presidio-analyzer").setLevel(logging.WARNING)

PRESIDIO_TYPES = {
    "PERSON": "PERSON",
    "EMAIL_ADDRESS": "EMAIL",
    "PHONE_NUMBER": "PHONE",
    "US_SSN": "SSN",
}
# Nine bare digits score 0.05 alone and 0.4 next to a word like "SSN".
MIN_SCORE = 0.35

# When spans overlap, the type listed first wins.
PRIORITY = ["ADDRESS", "EMAIL", "SSN", "ACCOUNT", "PHONE", "AMOUNT", "PERSON"]


@dataclass(frozen=True)
class Span:
    """A position in the text. It holds no raw value, so it is safe to print."""

    start: int
    end: int
    type: str


# --- Names -----------------------------------------------------------------

CAP = r"[A-ZÀ-ÖØ-Þ]"  # capital letter, including accented ones
TITLE = r"\b(?:Mr|Mrs|Ms|Miss|Mx|Dr|Prof)\b\.?"
TITLED_NAME = re.compile(rf"{TITLE}\s+({CAP}[\w'’-]+(?:[ \t]+{CAP}[\w'’-]+){{0,2}})")
LEADING_TITLE = re.compile(rf"{TITLE}\s+")

COMPANY_SUFFIX = (
    r"(?:Advisors|Advisers|Associates|Bank|Brokerage|Capital|Company|Co|Corporation|Corp"
    r"|Group|Incorporated|Inc|Insurance|Investments|Limited|Ltd|LLC|L\.L\.C|LLP|LP|Management"
    r"|Partners|PLC|Securities)"
)
# "and" is not allowed inside, or "Ann Lee and Acme Advisors" would protect Ann Lee.
COMPANY = re.compile(
    rf"\b{CAP}[\w'’.-]*(?:[ \t]+(?:&[ \t]+)?{CAP}[\w'’.-]*){{0,3}},?[ \t]+(?:&[ \t]+)?{COMPANY_SUFFIX}\b"
)

NAME_ENDINGS = {"jr", "sr", "ii", "iii", "iv"}
NAME_PARTICLES = {"de", "del", "della", "der", "den", "di", "da", "la", "le", "van", "von", "bin", "al"}


def name_words(name: str) -> list[str]:
    """Split a name into words, dropping endings such as Jr."""
    words = [w.strip(".,") for w in name.split()]
    return [w for w in words if w and w.lower() not in NAME_ENDINGS]


def surname(name: str) -> str:
    """'Daniel Hayes Jr.' -> 'Hayes', 'Anna de la Cruz' -> 'de la Cruz'."""
    words = name_words(name)
    start = len(words) - 1
    while start > 1 and words[start - 1].lower() in NAME_PARTICLES:
        start -= 1
    return " ".join(words[start:])


# --- Accounts and addresses --------------------------------------------------

ACCOUNT_PATTERNS = [
    re.compile(r"#[A-Z]{1,4}-?\d{4,}\b"),  # #AC-10452
    re.compile(r"\b[A-Z]{2,4}-\d{5,}\b"),  # AC-10452
    re.compile(  # account number 12345678
        r"\b(?i:account|acct)\b\.?(?:\s+(?i:number|no\.?|ending in))?(?:\s+is)?\s*[:#]?\s*"
        r"(#?(?:[A-Z]{1,4}-?)?\d{4,}(?:-\d+)*)\b"
    ),
]

STATE = (
    r"(?:[A-Z]{2}|Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida"
    r"|Georgia|Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland"
    r"|Massachusetts|Michigan|Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|Hampshire"
    r"|Jersey|Mexico|York|Carolina|Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Island|Tennessee"
    r"|Texas|Utah|Vermont|Virginia|Washington|Wisconsin|Wyoming)"
)
STREET_TYPE = (
    r"(?:Street|St|Avenue|Ave|Road|Rd|Lane|Ln|Drive|Dr|Court|Ct|Boulevard|Blvd|Way|Place|Pl"
    r"|Terrace|Circle|Cir|Parkway|Pkwy|Highway|Hwy)"
)
ADDRESS_START = r"(?:\b\d{1,6}[A-Za-z]?|\bP\.?\s?O\.?\s?Box\s+\d+)"
ADDRESS_PATTERNS = [
    # Number, then capitalised words, up to "STATE ZIP". May cross one line break.
    re.compile(
        rf"{ADDRESS_START}(?:,?[ \t]*\n?[ \t]*(?<=\s)[A-Z0-9#][\w.'’#-]*){{0,12}}?"
        rf",?\s+{STATE}\.?\s+\d{{5}}(?:-\d{{4}})?\b"
    ),
    # Street line or P.O. Box written without a city and ZIP.
    re.compile(rf"\b\d{{1,6}}[A-Za-z]?(?:[ \t]+[A-Z0-9][\w.'’-]*){{1,4}}?[ \t]+{STREET_TYPE}\b"),
    re.compile(r"\bP\.?\s?O\.?\s?Box\s+\d+"),
]
ZIP_PLUS_4 = re.compile(r"\d{5}-\d{4}")

# --- Amounts -----------------------------------------------------------------

NUMBER = r"\d+(?:,\d{3})*(?:\.\d+)?"
AMOUNT = re.compile(
    rf"(?:[$€£]|\bUSD)\s?{NUMBER}(?:\s?(?:thousand|million|billion|trillion|[KkMmBb])\b)?"
    rf"|\b{NUMBER}(?:\s(?:thousand|million|billion|trillion))?\s(?:US\s)?dollars\b"
)
# A full stop after a title or an initial does not end a sentence.
SENTENCE_END = re.compile(
    r"(?<!\bMr\.)(?<!\bMrs\.)(?<!\bMs\.)(?<!\bDr\.)(?<!\bProf\.)(?<!\b[A-Z]\.)"
    r"(?<=[.!?])\s+|\n\s*\n"
)
CLAUSE_END = re.compile(r",(?!\d)|;|\s[-–—]\s")

CLIENT_WORD = re.compile(
    r"\b(?:the (?:client|customer|investor|account holder)|your|his|her|he|she|my)\b", re.I
)
FINANCE_WORD = re.compile(
    r"\b(?:balances?|deposit(?:s|ed)?|withdr[ae]w(?:s|n|als?)?|holdings?|invested|portfolio"
    r"|contribut(?:ed|ions?)|transfer(?:s|red)?|net worth|salary)\b",
    re.I,
)
# Finance words also appear in market news ("Investors withdrew $4 billion").
MARKET_WORD = re.compile(
    r"\b(?:investors|industry|economy|nationwide|markets|(?:stock|bond|whole|entire) market(?! value))\b",
    re.I,
)


def piece_around(text: str, start: int, end: int, separator: re.Pattern) -> tuple[int, int]:
    """Return the bounds of the sentence or clause that contains text[start:end]."""
    left, right = 0, len(text)
    for match in separator.finditer(text):
        if match.end() <= start:
            left = match.end()
        elif match.start() >= end:
            right = match.start()
            break
    return left, right


def find_client_amounts(text: str, spans: list[Span]) -> list[Span]:
    """Return amounts tied to a client. Market figures and prices are left alone.

    An amount is masked when any of these is true:
      1. its sentence contains a detected person or account number
      2. its clause contains a client word ("your", "the client", "her")
      3. the document has a person or account, and its clause has a personal
         finance word ("balance") and no market word ("investors")
    """
    clients = [s for s in spans if s.type in ("PERSON", "ACCOUNT")]
    found = []
    for match in AMOUNT.finditer(text):
        start, end = match.span()
        left, right = piece_around(text, start, end, SENTENCE_END)
        sentence = text[left:right]
        c_left, c_right = piece_around(sentence, start - left, end - left, CLAUSE_END)
        clause = sentence[c_left:c_right]

        named = any(s.start < right and s.end > left for s in clients)
        personal = clients and FINANCE_WORD.search(clause) and not MARKET_WORD.search(clause)
        if named or CLIENT_WORD.search(clause) or personal:
            found.append(Span(start, end, "AMOUNT"))
    return found


# --- Detection -----------------------------------------------------------------


@lru_cache(maxsize=1)
def get_analyzer() -> AnalyzerEngine:
    """Loading the language model takes seconds, so do it once."""
    return AnalyzerEngine()


def find_with_presidio(text: str) -> list[Span]:
    results = get_analyzer().analyze(
        text=text, language="en", entities=list(PRESIDIO_TYPES), score_threshold=MIN_SCORE
    )
    spans = []
    for r in results:
        start, end, kind = r.start, r.end, PRESIDIO_TYPES[r.entity_type]
        # A ZIP+4 near the word "SSN" gets boosted, but no SSN is written 5-4.
        if kind == "SSN" and ZIP_PLUS_4.fullmatch(text, start, end):
            continue
        if kind == "PERSON":
            # Keep the title and possessive visible: "Mr. [CLIENT_1]'s".
            title = LEADING_TITLE.match(text, start, end)
            start = title.end() if title else start
            end -= len(re.search(r"(?:['’][sS])?$", text[start:end]).group())
        if start < end:
            spans.append(Span(start, end, kind))
    return spans


def find_exact(text: str, value: str, kind: str) -> list[Span]:
    """Find every whole-word use of value, even if split across lines."""
    pattern = r"\s+".join(re.escape(word) for word in value.split())
    return [Span(*m.span(), kind) for m in re.finditer(rf"(?<!\w){pattern}(?!\w)", text)]


def find_repeats(text: str, spans: list[Span]) -> list[Span]:
    """Find other uses of names and numbers that we already know are PII."""
    values = set()
    for s in spans:
        value = text[s.start : s.end]
        if s.type in ("SSN", "ACCOUNT", "PHONE"):
            values.add((value, s.type))
        elif s.type == "PERSON":
            titled = re.search(rf"{TITLE}\s+$", text[: s.start])
            # A lone word without a title may be a first name such as "Grace" or
            # "Will", so it is masked only where Presidio tagged it.
            if len(name_words(value)) > 1 or titled:
                values.update({(value, s.type), (surname(value), s.type)})
    repeats = []
    for value, kind in values:
        if len(value) < 2:
            continue
        # Capitals must match, so the surname "Price" does not hit "price".
        for form in {value, value.title(), value.upper()}:
            repeats += find_exact(text, form, kind)
    return repeats


def inside(span: Span, others: list[Span]) -> bool:
    return any(o.start <= span.start and span.end <= o.end for o in others)


def merge_overlaps(spans: list[Span]) -> list[Span]:
    """Join overlapping spans into one, so no part of either is left visible."""
    merged: list[Span] = []
    for s in sorted(spans, key=lambda s: (s.start, s.end)):
        if merged and s.start < merged[-1].end:
            last = merged.pop()
            kind = min(last.type, s.type, key=PRIORITY.index)
            s = Span(last.start, max(last.end, s.end), kind)
        merged.append(s)
    return merged


def detect(text: str) -> list[Span]:
    """Return all PII spans, sorted and without overlaps."""
    spans = find_with_presidio(text)

    for pattern in ACCOUNT_PATTERNS:
        for m in pattern.finditer(text):
            spans.append(Span(*m.span(m.lastindex or 0), "ACCOUNT"))
    for pattern in ADDRESS_PATTERNS:
        spans += [Span(*m.span(), "ADDRESS") for m in pattern.finditer(text)]
    # Backup for names Presidio missed. Where it found one, its boundaries are better.
    for m in TITLED_NAME.finditer(text):
        name = Span(*m.span(1), "PERSON")
        if not any(s.start < name.end and s.end > name.start for s in spans):
            spans.append(name)

    companies = [
        Span(*m.span(), "COMPANY") for m in COMPANY.finditer(text) if not re.search(TITLE, m.group())
    ]

    def without_companies(items: list[Span]) -> list[Span]:
        return [s for s in items if s.type != "PERSON" or not inside(s, companies)]

    spans = without_companies(spans)
    # A name inside an address, such as "Hayes Street", is not a person mention.
    addresses = [s for s in spans if s.type == "ADDRESS"]
    spans = [s for s in spans if s.type != "PERSON" or not inside(s, addresses)]
    spans += without_companies(find_repeats(text, spans))
    spans = merge_overlaps(spans)
    spans += find_client_amounts(text, spans)
    return merge_overlaps(spans)
