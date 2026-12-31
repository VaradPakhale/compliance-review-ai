"""Find PII in a document and return clean, non-overlapping spans.

Order of work in detect():
  1. Presidio finds people, emails, phones and SSNs.
  2. Our own regexes add accounts, addresses, cards, birth dates, names after a
     title, names of family trusts and columns of client tables.
  3. Company names are removed from the people list.
  4. Every later use of a known name or number is added.
     Names the officer entered at upload are always added.
  5. Dollar amounts are added only when they look tied to a client.
  6. Overlaps are merged.

When unsure we mask: hiding too much is safer than leaking.

Everything here expects text that has been through clean() in cleaning.py.
"""

import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache

from presidio_analyzer import AnalyzerEngine

from app.masking.cleaning import clean
from app.masking.tables import find_table_values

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
PRIORITY = ["ADDRESS", "EMAIL", "CARD", "DOB", "SSN", "ACCOUNT", "PHONE", "AMOUNT", "PERSON"]

# The same number can be written with different punctuation.
NUMBER_TYPES = ("SSN", "ACCOUNT", "PHONE", "CARD")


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

# Words that almost always end a company name.
COMPANY_SUFFIX = (
    r"(?:Advisors|Advisers|Associates|Co|Corporation|Corp|Incorporated|Inc|Limited|Ltd"
    r"|LLC|L\.L\.C|LLP|LP|Partners|PLC)"
)
# Words that also follow a client's name in normal text ("Helen Price Capital
# gains"). They do not prove it is a company, so the name before them is masked.
NOT_A_NAME = {
    "account", "bank", "brokerage", "capital", "company", "estate", "family", "foundation",
    "group", "insurance", "investments", "irrevocable", "living", "management", "revocable",
    "securities", "trust",
}  # fmt: skip
TRUST_ENDING = r"[ \t]+(?:(?:Family|Living|Revocable|Irrevocable)[ \t]+)+(?:Trust|Estate|Foundation)\b"
FAMILY_TRUST = re.compile(rf"\b(?!The\b)({CAP}[\w'’-]+(?:[ \t]+{CAP}[\w'’.-]*){{0,2}}?){TRUST_ENDING}")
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


def name_pattern(name: str) -> str:
    """Regex for a name, allowing line breaks, a middle initial and either apostrophe."""

    def flexible(words: list[str]) -> str:
        parts = [re.sub(r"['’]", "['’]", re.escape(w)) for w in words]
        # An initial may be written with or without its full stop.
        return r"\s+".join(p + r"\.?" if len(w) == 1 else p for p, w in zip(parts, words))

    words = name_words(name)
    options = [flexible(words)]
    if len(words) > 1:
        last = flexible(surname(name).split())
        options.append(rf"{flexible(words[:1])}\s+(?:\w\.?\s+)?{last}")
    return rf"(?<!\w)(?:{'|'.join(options)})(?!\w)"


# --- Accounts and addresses --------------------------------------------------

ACCOUNT_PATTERNS = [
    re.compile(r"#[A-Z]{1,4}-?\d{4,}\b"),  # #AC-10452
    re.compile(r"\b[A-Z]{2,4}-\d{5,}\b"),  # AC-10452
    re.compile(  # account number 12345678
        r"\b(?i:account|acct)\b\.?(?:\s+(?i:number|no\.?|ending in))?(?:\s+is)?\s*[:#]?\s*"
        r"(#?(?:[A-Z]{1,4}-?)?\d{4,}(?:-\d+)*)\b"
    ),
    # A long number made to look like one of our tokens: [SSN_912447086]
    re.compile(r"\[[A-Z]+_(\d{5,})\]"),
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

# --- Cards and birth dates ----------------------------------------------------

CARD = re.compile(
    r"(?<![\w-])(?:\d{4}([ -]?)\d{4}\1\d{4}\1\d{4}|\d{4}([ -]?)\d{6}\2\d{5}|\d{13,19})(?!\w)"
)

MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?"
DATE = (
    r"(?:\d{1,2}[/.-]\d{1,2}[/.-]\d{4}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2}|\d{4}-\d{2}-\d{2}"
    rf"|\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{MONTH},?\s+\d{{4}}"
    rf"|{MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}})(?!\d)"
)
BIRTH_WORD = r"\b(?:born|date of birth|birth\s?date|DOB|D\.O\.B)\b\.?"
BIRTH_DATES = [
    # The gap allows "born in Dover on ..." but stops at a comma, full stop or digit,
    # so an unrelated date later in the text is not caught.
    re.compile(rf"{BIRTH_WORD}[^.,;\n\d]{{0,30}}?\s*({DATE})", re.I),
    re.compile(rf"\b({DATE})\s*(?:\(|is\s+(?:his|her|their|the client's)\s+)\s*{BIRTH_WORD}", re.I),
]


def passes_checksum(number: str) -> bool:
    """Luhn check: real card numbers pass, most other long numbers fail."""
    digits = [int(c) for c in number if c.isdigit()]
    doubled = [d * 2 - 9 if d > 4 else d * 2 for d in digits[-2::-2]]
    return (sum(digits[-1::-2]) + sum(doubled)) % 10 == 0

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
      3. its clause has no market word ("investors"), and its sentence has a client
         word, or a finance word ("balance") if the document names a client

    Rule 3 reads the whole sentence so that "Your balance, as of June, is $5,000"
    is caught. The market word keeps "Investors placed $12 billion" visible.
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
        clue = CLIENT_WORD.search(sentence) or (clients and FINANCE_WORD.search(sentence))
        if named or CLIENT_WORD.search(clause) or (clue and not MARKET_WORD.search(clause)):
            found.append(Span(start, end, "AMOUNT"))
    return found


# --- Detection -----------------------------------------------------------------


@lru_cache(maxsize=1)
def get_analyzer() -> AnalyzerEngine:
    """Loading the language model takes seconds, so do it once."""
    return AnalyzerEngine()


def trim_name(text: str, start: int, end: int) -> tuple[int, int]:
    """Cut 'The' from the front and words like 'Capital' or 'Trust' from the end."""
    words = [Span(*m.span(), "") for m in re.finditer(r"\S+", text[start:end])]
    if len(words) > 1 and text[start:end].startswith("The "):
        words = words[1:]
    while len(words) > 1 and text[start:end][words[-1].start : words[-1].end].lower() in NOT_A_NAME:
        words = words[:-1]
    return (start + words[0].start, start + words[-1].end) if words else (start, end)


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
            start, end = trim_name(text, start, end)
        if start < end:
            spans.append(Span(start, end, kind))
    return spans


def value_key(kind: str, value: str) -> str:
    """Return the same key for the same value written in different ways."""
    if kind in NUMBER_TYPES:
        return re.sub(r"[^a-z0-9]", "", value.lower())  # ignore dashes, spaces and "#"
    return " ".join(value.lower().replace("’", "'").split())


def find_name(text: str, name: str, flags: int = 0) -> list[Span]:
    return [Span(*m.span(), "PERSON") for m in re.finditer(name_pattern(name), text, flags)]


def find_value(text: str, kind: str, value: str) -> list[Span]:
    """Find every use of one known PII value.

    The masker and the gateway's final guard both use this, so they always agree
    on what counts as the same value.
    """
    if sum(c.isalnum() for c in value) < 2:
        return []  # a single letter would match almost anywhere

    if kind == "PERSON":
        words = name_words(value)
        if len(words) > 1:
            # Also the surname alone, even if the document never used it that way.
            last = surname(value)
            alone = find_value(text, kind, last) if last != " ".join(words) else []
            return find_name(text, value, re.IGNORECASE) + alone
        # Capitals must match, so the surname "Price" does not hit "price".
        forms = {value, value.title(), value.upper()} if words else set()
        return [span for form in forms for span in find_name(text, form)]

    if kind == "AMOUNT":
        # Compare whole amounts, so "$500" does not match inside "$500,000".
        key = value_key(kind, value)
        return [
            Span(*m.span(), kind) for m in AMOUNT.finditer(text) if value_key(kind, m.group()) == key
        ]

    if kind in NUMBER_TYPES:
        characters = value_key(kind, value)
        # Long numbers may be written with other punctuation: 912-44-7086, 912447086.
        gap = r"[\s().-]{0,3}" if len(characters) >= 7 else "-?"
        pattern = rf"#?(?<![A-Za-z0-9]){gap.join(characters)}(?![A-Za-z0-9])"
    else:
        pattern = rf"(?<!\w){r'\s+'.join(re.escape(w) for w in value.split())}(?!\w)"
    return [Span(*m.span(), kind) for m in re.finditer(pattern, text, re.IGNORECASE)]


def find_repeats(text: str, spans: list[Span], known_names: list[str]) -> list[Span]:
    """Find other uses of names and numbers that we already know are PII."""
    repeats: list[Span] = []
    names = set(known_names)
    for s in spans:
        value = text[s.start : s.end]
        if s.type in NUMBER_TYPES or s.type == "DOB":
            repeats += find_value(text, s.type, value)
        elif s.type == "PERSON":
            certain = re.search(rf"{TITLE}\s+$", text[: s.start]) or re.match(
                TRUST_ENDING, text[s.end :]
            )
            # A lone word without a title may be a first name such as "Grace" or
            # "Will", so it is masked only where Presidio tagged it.
            if len(name_words(value)) > 1 or certain:
                names.add(value)
    for name in names | {surname(name) for name in names}:
        repeats += find_value(text, "PERSON", name)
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


def clean_known_names(known_names: Iterable[str]) -> list[str]:
    """Drop titles, extra spaces and entries without a usable name. Clean the rest."""
    names = [" ".join(clean(name).text.split()) for name in known_names]
    names = [LEADING_TITLE.sub("", name, count=1) for name in names]
    return [name for name in names if name_words(name)]


def detect(text: str, known_names: Iterable[str] = ()) -> list[Span]:
    """Return all PII spans, sorted and without overlaps.

    known_names are client names entered by the officer. They are always masked.
    """
    known_names = clean_known_names(known_names)
    spans = find_with_presidio(text)

    for pattern in ACCOUNT_PATTERNS:
        for m in pattern.finditer(text):
            spans.append(Span(*m.span(m.lastindex or 0), "ACCOUNT"))
    for pattern in ADDRESS_PATTERNS:
        spans += [Span(*m.span(), "ADDRESS") for m in pattern.finditer(text)]
    spans += [
        Span(*m.span(), "CARD") for m in CARD.finditer(text) if passes_checksum(m.group())
    ]
    for pattern in BIRTH_DATES:
        spans += [Span(*m.span(1), "DOB") for m in pattern.finditer(text)]
    spans += [Span(*m.span(1), "PERSON") for m in FAMILY_TRUST.finditer(text)]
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
    spans += without_companies(find_repeats(text, spans, known_names))
    # Added after the company filter on purpose: a client column and the officer's list win.
    spans += [Span(*found) for found in find_table_values(text)]
    for name in known_names:
        spans += find_name(text, name, re.IGNORECASE)
    spans = merge_overlaps(spans)
    spans += find_client_amounts(text, spans)
    return merge_overlaps(spans)
