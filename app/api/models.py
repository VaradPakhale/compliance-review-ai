"""What the API accepts, and what it says when a request is not valid."""

from collections.abc import Sequence
from typing import Annotated, Any, Literal, get_args

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from app.absence.disclosures import DocumentType
from app.masking.detector import clean_known_names

MAX_CHARS = 100_000  # masking this much takes about 10 seconds
# One character can take 12 bytes in JSON ("\ud83d\ude00"), and names need some room too.
MAX_BODY_BYTES = 1_500_000


def no_broken_characters(value: str) -> str:
    # Half an emoji ("\ud83d" alone) is valid JSON, but cannot be masked or saved.
    # Zero characters mean the file was read wrongly. "J\0a\0n\0e" would not be masked.
    if any("\ud800" <= c <= "\udfff" or c == "\0" for c in value):
        raise ValueError
    return value


def not_blank(value: str) -> str:
    if not value.strip():
        raise ValueError
    return value


def is_txt(value: str) -> str:
    if not value.lower().endswith(".txt"):
        raise ValueError
    return value


def usable_name(value: str) -> str:
    # The masker drops names such as "...". The officer would think they are masked.
    if not clean_known_names([value]):
        raise ValueError
    return value


def short_text(max_length: int) -> Any:
    """A str type. Spaces are stripped before the length is checked, so " " is refused."""
    limits = StringConstraints(strip_whitespace=True, min_length=1, max_length=max_length)
    return Annotated[str, limits, AfterValidator(no_broken_characters)]


def long_text(max_length: int) -> Any:
    """A str type that is kept exactly as it was sent."""
    return Annotated[str, Field(max_length=max_length), AfterValidator(no_broken_characters)]


class Request(BaseModel):
    # strict: "yes" or 1 is not accepted where true is needed.
    model_config = ConfigDict(extra="forbid", strict=True)


class UploadRequest(Request):
    filename: Annotated[short_text(255), AfterValidator(is_txt)] = Field(repr=False)
    # Not stripped: the officer must see exactly what was uploaded.
    text: Annotated[long_text(MAX_CHARS), AfterValidator(not_blank)] = Field(repr=False)
    document_type: DocumentType  # chosen by the officer, never guessed
    known_names: list[Annotated[short_text(100), AfterValidator(usable_name)]] = Field(
        default=[], max_length=50, repr=False
    )


class AnalyzeRequest(Request):
    fresh: bool = False


class DecisionRequest(Request):
    officer: short_text(100) = Field(repr=False)
    decision: Literal["approved", "rejected"]
    # The time of the analysis the officer saw. If there is a newer one, we refuse.
    analysed_at: str
    note: long_text(2000) | None = Field(default=None, repr=False)
    confirm_incomplete: bool = False


FIELD_HELP = {
    "filename": "a file name ending in .txt, up to 255 characters",
    "text": f"text that is not blank, up to {MAX_CHARS:,} characters, with no broken characters",
    "document_type": f"one of {', '.join(get_args(DocumentType))}",
    "known_names": "a list of up to 50 names, each up to 100 characters",
    "fresh": "true or false",
    "officer": "the officer's name, up to 100 characters",
    "decision": '"approved" or "rejected"',
    "analysed_at": "the analysed_at value of the analysis you are deciding on",
    "note": "text of up to 2,000 characters",
    "confirm_incomplete": "true or false",
}


def explain(errors: Sequence[Any]) -> list[str]:
    """Describe what is wrong without repeating any input.

    Even a field name can hold a client's name, so only our own field names are used.
    """
    problems = []
    for error in errors:
        field = error["loc"][1] if len(error["loc"]) > 1 else None
        if error["type"] == "json_invalid":
            problem = "The request is not valid JSON."
        elif field in FIELD_HELP and error["type"] != "extra_forbidden":
            problem = f"{field} must be {FIELD_HELP[field]}."
        elif error["type"] == "extra_forbidden":
            problem = "The request has a field that is not allowed here."
        else:
            problem = "The request must be a JSON object, sent as application/json."
        if problem not in problems:
            problems.append(problem)
    return problems
