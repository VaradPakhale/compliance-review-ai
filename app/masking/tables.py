"""Find client details in rows separated by tabs, "|" or commas, such as a saved spreadsheet.

A number in a table has no word like "SSN" beside it, so the normal checks miss it. There
are only two rules: a column with a clear header word, and a cell that is only a long number.
"""

import re
from collections.abc import Iterator

# Header words in small letters. The whole header cell must match one of them.
CLIENT_HEADERS = {
    "client": "PERSON", "client name": "PERSON", "customer": "PERSON", "customer name": "PERSON",
    "first": "PERSON", "first name": "PERSON", "last": "PERSON", "last name": "PERSON",
    "surname": "PERSON", "ssn": "SSN", "social security number": "SSN", "dob": "DOB",
    "date of birth": "DOB", "account number": "ACCOUNT", "account no": "ACCOUNT",
}  # fmt: skip
# These are also used for funds and fees ("Name | Amount"), so they count only in a table
# that has one of the headers above.
OTHER_HEADERS = {
    "name": "PERSON", "full name": "PERSON", "account": "ACCOUNT", "phone": "PHONE",
    "email": "EMAIL", "address": "ADDRESS", "balance": "AMOUNT", "amount": "AMOUNT",
}  # fmt: skip

LONG_NUMBER = re.compile(r"\d{8,17}")
QUOTED = re.compile(r'"[^"]*"')
COMMA_CELL = re.compile(r'(?:^|,)("[^"]*"|[^",]*)(?=,|$)')
OTHER_CELL = {"\t": re.compile(r"(?:^|\t)([^\t]*)"), "|": re.compile(r"(?:^|\|)([^|]*)")}

Cell = tuple[int, int, str]  # start, end, text


def split_row(line: str, start: int) -> list[Cell]:
    """Return the cells of one line, or an empty list if it is not a table row."""
    # In a sentence a space follows the comma, so a comma row may not have one.
    commas = QUOTED.sub("", line)
    if "\t" in line:
        pattern = OTHER_CELL["\t"]
    elif "|" in line:
        pattern = OTHER_CELL["|"]
    elif commas.count(",") >= 2 and ", " not in commas:
        pattern = COMMA_CELL
    else:
        return []
    cells = []
    for match in pattern.finditer(line):
        value = match[1].strip(' "\r')
        at = start + match.start(1) + match[1].find(value)
        cells.append((at, at + len(value), value))
    return cells


def read_header(cells: list[Cell]) -> dict[int, str]:
    """Return {column number: type}, or nothing if this is not the header of a client table."""
    words = [text.lower().rstrip(".:") for _, _, text in cells]
    if not CLIENT_HEADERS.keys() & set(words):
        return {}
    known = CLIENT_HEADERS | OTHER_HEADERS
    header = {column: known[word] for column, word in enumerate(words) if word in known}
    # One is not enough: "Client | Fee" may list kinds of clients, such as "Retail".
    return header if len(header) > 1 else {}


def find_table_values(text: str) -> Iterator[tuple[int, int, str]]:
    """Yield (start, end, type). A header counts until the first line that is not a row."""
    header: dict[int, str] = {}
    start = 0
    for line in text.split("\n"):
        cells = split_row(line, start)
        start += len(line) + 1
        if not cells:
            header = {}
        elif new := read_header(cells):
            header = new
        else:
            for column, (a, b, value) in enumerate(cells):
                kind = header.get(column)
                # Words need two letters in a row, so "n/a" stays visible.
                needed = r"[^\W\d_]{2}" if kind in ("PERSON", "EMAIL", "ADDRESS") else r"\d"
                if kind and re.search(needed, value):
                    yield a, b, kind
                elif LONG_NUMBER.fullmatch(value):
                    yield a, b, "ACCOUNT"
