"""Make a cleaned copy of a text, only for searching. The original is never changed.

"J<Cyrillic a>ne", "Ja<zero-width space>ne" and full-width digits look normal to a person,
but no search for "Jane" or for a number finds them. The masker searches the cleaned copy
instead, and CleanText says where each character came from. The final leak check in
app/llm/client.py uses the same clean(), so the two always agree.
"""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field

# Latin letter -> letters from other alphabets that look the same. Written as codes, because
# nobody could see the difference here. Not complete: there are thousands of look-alikes.
LOOKALIKES = {
    # Cyrillic
    "A": "\u0410", "B": "\u0412", "C": "\u0421", "E": "\u0415", "H": "\u041d", "I": "\u0406",
    "J": "\u0408", "K": "\u041a", "M": "\u041c", "O": "\u041e", "P": "\u0420", "S": "\u0405",
    "T": "\u0422", "X": "\u0425", "Y": "\u04ae", "a": "\u0430", "c": "\u0441", "d": "\u0501",
    "e": "\u0435", "h": "\u04bb", "i": "\u0456", "j": "\u0458", "l": "\u04cf", "o": "\u043e",
    "p": "\u0440", "q": "\u051b", "s": "\u0455", "w": "\u051d", "x": "\u0445", "y": "\u0443",
}  # fmt: skip
GREEK = {
    "A": "\u0391", "B": "\u0392", "E": "\u0395", "H": "\u0397", "I": "\u0399", "K": "\u039a",
    "M": "\u039c", "N": "\u039d", "O": "\u039f", "P": "\u03a1", "T": "\u03a4", "X": "\u03a7",
    "Y": "\u03a5", "Z": "\u0396", "a": "\u03b1", "i": "\u03b9", "j": "\u03f3", "o": "\u03bf",
    "p": "\u03c1", "u": "\u03c5", "v": "\u03bd",
}  # fmt: skip
# Dashes that Word and PDFs use inside numbers. The long dash (U+2014) separates words.
DASHES = "\u2010\u2011\u2012\u2013\u2212\ufe63"
REPLACE = {
    **{other: latin for table in (LOOKALIKES, GREEK) for latin, other in table.items()},
    **dict.fromkeys(DASHES, "-"),
    "\x85": "\n",
}
# Characters that take no visible space but are not in Unicode's "format" group.
INVISIBLE = {"\u034f", "\u115f", "\u1160", "\u3164", "\uffa0"}

PLAIN = re.compile(r"[\t\n\v\f\r -~]*")

# A value split over two lines is joined again. Each rule removes only the line break,
# unless it says otherwise. Two breaks in a row are a new paragraph, and are kept.
BREAK = r"[ \t]*\r?\n[ \t]*"
SPLIT_VALUE = re.compile(
    rf"(?<=[A-Za-z0-9]-){BREAK}(?=[\dA-Z])"  # 987-65-/4321, #AC-/99120, Lee-/Park
    rf"|(?<=[^\W\d_])-{BREAK}(?=[a-z])"  # Smi-/th: the dash goes too
    rf"|(?<=@){BREAK}(?=\w)|(?<=\w){BREAK}(?=@\w)"  # jane@/example.com
    rf"|(?<=\d,){BREAK}(?=\d{{3}}(?!\d))"  # $125,/000
    rf"|(?P<space>(?<=\d{{3}}\)){BREAK}(?=\d{{3}})"  # (555)/201-0147 needs a space
    rf"|(?<=\d{{4}} \d{{4}}){BREAK}(?=\d{{4}})"  # a card number, after 8 or 12 digits
    rf"|(?<=\d{{4}}){BREAK}(?=\d{{4}} \d{{4}} \d{{4}}(?!\d)))"  # or after 4
)


@dataclass(frozen=True)
class CleanText:
    """text[i] comes from original[starts[i]:ends[i]]."""

    text: str = field(repr=False)
    starts: Sequence[int] = field(repr=False)
    ends: Sequence[int] = field(repr=False)

    def widen(self, start: int, end: int) -> tuple[int, int]:
        """Never cut an original character in half: one "ffi" character becomes three."""
        while start > 0 and self.starts[start - 1] == self.starts[start]:
            start -= 1
        while end < len(self.text) and self.starts[end] == self.starts[end - 1]:
            end += 1
        return start, end

    def in_original(self, start: int, end: int) -> tuple[int, int]:
        return self.starts[start], self.ends[end - 1]


def is_picture(c: str, kind: str) -> bool:
    """True for emoji and other symbols, but not for a letter in a circle or a "TM" sign.

    Read as a space, because a name that touches an emoji can be missed.
    """
    skin_colour = "\U0001f3fb" <= c <= "\U0001f3ff"
    return skin_colour or kind == "So" and not unicodedata.decomposition(c)


def clean_character(c: str) -> str:
    """Return the plain form of one character, or "" if it is invisible."""
    if c in REPLACE:
        return REPLACE[c]
    kind = unicodedata.category(c)
    if kind in ("Cf", "Cc") and c not in "\t\n\v\f\r" or c in INVISIBLE:
        return ""
    if kind == "Nd":
        return str(unicodedata.decimal(c))  # full-width, Arabic and other digits
    if kind == "Zs" or is_picture(c, kind):
        return " "
    if kind in ("Zl", "Zp"):
        return "\n"
    # Full-width, bold and circled letters, and joined letters such as "ffi".
    if unicodedata.decomposition(c).startswith(("<wide>", "<font>", "<circle>")) or (
        "\ufb00" <= c <= "\ufb06"
    ):
        plain = unicodedata.normalize("NFKC", c)
        return "".join(REPLACE.get(p, p) for p in plain)
    return c


def clean_characters(text: str) -> tuple[str, list[int], list[int]]:
    letters: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    known: dict[str, str] = {}
    hidden_at = None  # where the last invisible character was, if nothing came after it
    for at, c in enumerate(text):
        if unicodedata.category(c) == "Mn":  # an accent, or an emoji style mark
            # "e" and a separate accent become one letter. Other marks are only left out.
            if letters:
                joined = unicodedata.normalize("NFC", letters[-1] + c)
                if len(joined) == 1:
                    letters[-1] = joined
                ends[-1] = at + 1
            continue
        if c not in known:
            known[c] = clean_character(c)
        if not known[c]:
            hidden_at = at
            continue
        # "Jane<invisible>Smith" is two words, but "Ja<invisible>ne" is one.
        if hidden_at is not None and letters and letters[-1].islower() and known[c][0].isupper():
            letters.append(" ")
            starts.append(hidden_at)
            ends.append(hidden_at + 1)
        hidden_at = None
        for plain in known[c]:
            letters.append(plain)
            starts.append(at)
            ends.append(at + 1)
    return "".join(letters), starts, ends


def join_split_values(text: str, starts: Sequence[int], ends: Sequence[int]) -> CleanText:
    breaks = list(SPLIT_VALUE.finditer(text))
    if not breaks:
        return CleanText(text, starts, ends)
    letters: list[str] = []
    new_starts: list[int] = []
    new_ends: list[int] = []
    position = 0
    for found in breaks:
        a, b = found.span()
        letters.append(text[position:a])
        new_starts += starts[position:a]
        new_ends += ends[position:a]
        if found["space"]:
            letters.append(" ")
            new_starts.append(starts[a])
            new_ends.append(ends[b - 1])
        position = b
    letters.append(text[position:])
    new_starts += starts[position:]
    new_ends += ends[position:]
    return CleanText("".join(letters), new_starts, new_ends)


def clean(text: str) -> CleanText:
    if PLAIN.fullmatch(text):  # almost every document, so keep it fast
        return join_split_values(text, range(len(text)), range(1, len(text) + 1))
    return join_split_values(*clean_characters(text))
