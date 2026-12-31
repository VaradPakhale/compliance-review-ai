"""What the disclosure check returns. It holds masked text only."""

from pydantic import BaseModel, ConfigDict

from app.absence.disclosures import Disclosure, DocumentType
from app.inspection.result import MESSAGES as INSPECTION_MESSAGES
from app.inspection.rules import Severity

NO_DOCUMENT_TYPE = "NO_DOCUMENT_TYPE"

MESSAGES = {
    **INSPECTION_MESSAGES,
    NO_DOCUMENT_TYPE: "This document was added before document types existed. To check its "
    "disclosures, upload it again and choose a type.",
}


class FoundDisclosure(BaseModel):
    """The AI quoted from this passage, and the quote was checked."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    disclosure_id: str
    passage: str  # the whole passage, so a short quote cannot hide a "not"
    start: int  # in the masked text, like end
    end: int


class MissingDisclosure(BaseModel):
    """A flag without a highlight, because there is nothing in the document to point at."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    disclosure_id: str
    severity: Severity
    closest_text: str
    start: int
    end: int
    distance: float  # 0 means the same meaning. It never decides anything.
    # True if the AI said the disclosure is there, but its quote is not in the document.
    quote_failed: bool = False


class DisclosureResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    document_type: DocumentType | None = None
    required: list[Disclosure] = []  # as they were worded at that time
    found: list[FoundDisclosure] = []
    missing: list[MissingDisclosure] = []
    problem: str | None = None  # a code from above, if nothing was checked

    @property
    def checked(self) -> bool:
        """True only if every required disclosure has an answer."""
        return (
            self.problem is None
            and self.document_type is not None
            and len(self.found) + len(self.missing) == len(self.required)
        )
