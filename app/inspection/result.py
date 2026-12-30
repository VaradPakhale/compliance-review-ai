"""What an inspection returns. There is no approval field: a human makes that decision."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field

from app.inspection.validator import Flag

RATE_LIMITED = "RATE_LIMITED"
AI_UNAVAILABLE = "AI_UNAVAILABLE"
AI_ERROR = "AI_ERROR"
AI_NOT_SET_UP = "AI_NOT_SET_UP"
BAD_JSON = "BAD_JSON"
BAD_FLAG = "BAD_FLAG"
LEAK_BLOCKED = "LEAK_BLOCKED"
INTERNAL_ERROR = "INTERNAL_ERROR"
EMPTY_DOCUMENT = "EMPTY_DOCUMENT"
ALREADY_MASKED = "ALREADY_MASKED"

# What the officer reads. Say what happened and what to do next.
MESSAGES = {
    RATE_LIMITED: "The AI service's usage limit was reached. Try again later.",
    AI_UNAVAILABLE: "The AI service is not available right now. Try again later.",
    AI_ERROR: "The AI service did not accept the request or gave no answer. "
    "If this happens again, contact support.",
    AI_NOT_SET_UP: "The AI service is not set up in this app. Contact support.",
    BAD_JSON: "The AI's answer could not be read. Try again.",
    BAD_FLAG: "Part of the AI's answer could not be read, so a violation may be missing. "
    "Try again.",
    LEAK_BLOCKED: "It was not sent to the AI, because it might have exposed client details. "
    "Trying again will not help. Please review it by hand.",
    INTERNAL_ERROR: "Something went wrong in this app. Contact support.",
    EMPTY_DOCUMENT: "It has no text.",
    ALREADY_MASKED: "It was processed before with different text or client names. "
    "Add it as a new document.",
}


class SectionResult(BaseModel):
    """What happened to one section. start and end are in the masked text."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    start: int
    end: int
    # "partly checked": some flags could be read and are kept, but at least one could not.
    status: Literal["checked", "partly checked", "not checked"]
    problem: str | None = None  # a code from above, if not fully checked
    # Shown so that "every flag was discarded" does not look like "no violations".
    discarded: dict[str, int] = {}


class InspectionResult(BaseModel):
    """Holds masked text only."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    document_id: str = Field(repr=False)  # a file name can contain a client's name
    flags: list[Flag] = []
    sections: list[SectionResult] = []
    problem: str | None = None  # set if the document could not be inspected at all

    @computed_field
    @property
    def complete(self) -> bool:
        """Worked out here, so it can never disagree with the sections."""
        return (
            self.problem is None
            and bool(self.sections)  # nothing checked must not look like all checked
            and all(section.status == "checked" for section in self.sections)
        )

    @computed_field
    @property
    def notices(self) -> list[str]:
        """What was not checked and why, in plain words for the officer."""
        if self.problem:
            return [f"The document was not checked. {MESSAGES[self.problem]}"]
        return [
            f"Section {number} of {len(self.sections)} was {s.status}. {MESSAGES[s.problem]}"
            for number, s in enumerate(self.sections, start=1)
            if s.problem
        ]
