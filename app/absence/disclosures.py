"""Load the required disclosures. They are simplified mocks, not legal text."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.inspection.rules import Severity

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "rules" / "disclosures.json"

# Nothing is required for OTHER.
DocumentType = Literal["INVESTMENT_AGREEMENT", "ACCOUNT_AGREEMENT", "NEWSLETTER", "BROCHURE", "OTHER"]


class Disclosure(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    disclosure_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    examples: tuple[str, ...] = Field(min_length=1, max_length=2)
    severity: Severity
    document_types: tuple[DocumentType, ...] = Field(min_length=1)


class DisclosureFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str
    disclosures: list[Disclosure] = Field(min_length=1)


def load_disclosures(path: Path = DEFAULT_PATH) -> list[Disclosure]:
    """Raise ValueError if the file is not valid."""
    disclosures = DisclosureFile.model_validate_json(Path(path).read_bytes()).disclosures
    if len({d.disclosure_id for d in disclosures}) != len(disclosures):
        raise ValueError("Two disclosures have the same disclosure_id.")
    return disclosures


def required_for(document_type: DocumentType, disclosures: list[Disclosure]) -> list[Disclosure]:
    return [d for d in disclosures if document_type in d.document_types]
