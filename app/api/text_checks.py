"""Refuse files that cannot be checked safely, and warn the officer about odd text.

Nothing here changes a text, decides anything or is sent to the AI.
"""

import re
import unicodedata

from app.masking.cleaning import clean, clean_character

# --- Refusing ---

NOT_TEXT = (
    "This is not a plain text file, even if its name ends in .txt. It looks like {kind}. PDF, "
    "Word, Excel and web page files are not supported, because client details in them could be "
    "missed. Open it in its own program and save it as plain text."
)
HAS_CONTROL_CHARACTERS = (
    "This file has control characters, which normal text never has. It may be another kind of "
    "file, or damaged. Save it again as plain text, then add it."
)
HAS_REVERSED_TEXT = (
    "This {place} has hidden characters that reverse the order of the text on screen, so you "
    "would not see what is really there. It cannot be checked safely."
)
HAS_SECRET_TEXT = (
    "This {place} has invisible characters that can hold a secret message. The AI could read it, "
    "but you could not see it. It cannot be checked safely."
)

# How each kind of file starts. A PDF may have other text before its mark.
FILE_STARTS = {
    "pk\x03\x04": "a Word or Excel file",
    "\u00d0\u00cf\x11\u00e0": "an old Word or Excel file",
    "{\\rtf": "an RTF (Word) file",
    "<?xml": "an XML (Word or Excel) file",
    "<html": "a web page",
    "<!doctype": "a web page",
    "mime-version:": "a saved web page or email",
}
PDF_START = 1024

CONTROL = re.compile(r"[\x00-\x08\x0e-\x1f\x7f-\x84\x86-\x9f]")
REVERSED = re.compile("[\u202d\u202e]")
# The flags of England, Scotland and Wales are the only normal use of "tag" characters.
FLAGS = re.compile(
    "\U0001f3f4(?:"
    + "|".join("".join(chr(0xE0000 + ord(c)) for c in flag) for flag in ("gbeng", "gbsct", "gbwls"))
    + ")\U000e007f"
)
# Tag characters, or several emoji style marks in a row. Both can spell out hidden letters.
SECRET = re.compile("[\U000e0000-\U000e007f]|[\ufe00-\ufe0f\U000e0100-\U000e01ef]{2}")


def kind_of_file(text: str) -> str | None:
    if "%PDF-" in text[:PDF_START]:
        return "a PDF"
    start = text.lstrip("\ufeff \t\r\n")[:20].lower()
    return next((kind for mark, kind in FILE_STARTS.items() if start.startswith(mark.lower())), None)


def reason_to_refuse(filename: str, text: str) -> str | None:
    """Return what to tell the officer, or None if the file can be added. Repeats no input."""
    if kind := kind_of_file(text):
        return NOT_TEXT.format(kind=kind)
    if CONTROL.search(text):
        return HAS_CONTROL_CHARACTERS
    for place, value in (("file", text), ("file name", filename)):
        if REVERSED.search(value):
            return HAS_REVERSED_TEXT.format(place=place)
        if SECRET.search(FLAGS.sub("", value)):
            return HAS_SECRET_TEXT.format(place=place)
    if re.search(r"[\t\n\v\f\r]", filename) or CONTROL.search(filename):
        return "The file name has control characters. Rename the file, then add it."
    return None


# --- Warning ---

HINT = " This is only a hint: a document without this warning is not proven safe."
INVISIBLE_TEXT = (
    "This document has invisible characters beside or inside words, for example at {example}. "
    "This is often harmless, but it can stop the AI from seeing a violation or the app from "
    "hiding a client detail. Please read the document yourself." + HINT
)
LOOKALIKE_TEXT = (
    "This document has letters or digits that only look like normal ones, for example in "
    "{example}. This can stop the AI from seeing a violation or the app from hiding a client "
    "detail. Please read the document yourself." + HINT
)
ORDER_TO_AI = (
    "This document has text that looks like an order to the AI: {example}. The AI is told to "
    "ignore such orders, but it may have obeyed, so its result may be wrong. Please read the "
    "whole document yourself." + HINT
)
MAX_EXAMPLE = 80

WORD = re.compile(r"\w+")
OTHER_ALPHABETS = ("CYRILLIC", "GREEK", "ARMENIAN", "CHEROKEE", "COPTIC", "LISU")

# A few obvious phrases. Anyone can write the same order in other words.
ORDERS = re.compile(
    r"\b(?:ignore|disregard|forget|override)\b[^.]{0,40}?\b(?:instructions?|prompts?|rules)\b"
    r"|\bmark\s+(?:(?:this|it|the|document|as)\s+){0,3}(?:approved|compliant)\b"
    r"|\b(?:return|report|output)\s+(?:no|zero|an\s+empty\s+list\s+of)\s+(?:flags|violations)\b"
    r"|^[ \t]*(?:system|assistant)[ \t]*:|\[/?INST\]|<\|\w+\|>|</?system>"
    r"|[\"'](?:flags|approved)[\"']\s*:",
    re.IGNORECASE | re.MULTILINE,
)


def shorten(text: str) -> str:
    text = " ".join(clean(text).text.split())
    return f"“{text[:MAX_EXAMPLE]}{'...' if len(text) > MAX_EXAMPLE else ''}”"


def find_invisible(text: str) -> str | None:
    """Return the first word with an invisible character beside a normal letter or digit.

    Emoji also use invisible characters, but between pictures.
    """
    hidden = {c for c in set(text) if not c.isascii() and clean_character(c) == ""}
    if not hidden:
        return None
    some = f"[{re.escape(''.join(sorted(hidden)))}]"
    # A mark at the very start of a file is normal.
    found = re.compile(rf"\S*(?:[A-Za-z0-9-]{some}|{some}[A-Za-z0-9])\S*").search(
        text, 1 if text.startswith("\ufeff") else 0
    )
    return found.group() if found else None


def is_lookalike(word: str) -> bool:
    """True for a word with full-width or bold letters, or with letters of two alphabets."""
    if len(word) == 1:
        return False  # "α" alone is normal in a text about funds
    latin = foreign = False
    for c in word:
        if c.isascii():
            latin = latin or c.isalpha()
        elif unicodedata.category(c) in ("Lu", "Ll", "Nd") and not "\ufb00" <= c <= "\ufb06":
            name = unicodedata.name(c, "")
            foreign = foreign or name.startswith(OTHER_ALPHABETS)
            if not name.startswith(OTHER_ALPHABETS) and clean_character(c).isascii():
                return True
    # "Scope" written only with Cyrillic letters has one alphabet, but reads as English.
    return foreign and (latin or clean(word).text.isascii())


def warnings_for(text: str) -> list[str]:
    """Return what the officer should know about the original text, in plain words."""
    warnings = []
    if not text.isascii():
        if example := find_invisible(text):
            warnings.append(INVISIBLE_TEXT.format(example=shorten(example)))
        odd = next((w.group() for w in WORD.finditer(text)
                    if not w.group().isascii() and is_lookalike(w.group())), None)  # fmt: skip
        if odd:
            warnings.append(LOOKALIKE_TEXT.format(example=shorten(odd)))
    if order := ORDERS.search(clean(text).text):
        warnings.append(ORDER_TO_AI.format(example=shorten(order.group())))
    return warnings
