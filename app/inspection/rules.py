"""Load the compliance rules and choose which ones apply to a section."""

from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from app.inspection.sections import Section

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "rules" / "rules.json"

Severity = Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]


class Rule(BaseModel):
    # "forbid" turns a misspelled field into an error instead of ignoring it.
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    rule_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    severity: Severity


def load_rules(path: Path = DEFAULT_PATH) -> list[Rule]:
    """Raise ValueError if the file is not a valid list of rules."""
    rules = TypeAdapter(list[Rule]).validate_json(Path(path).read_bytes())
    if not rules:
        raise ValueError("The rules file is empty.")  # else every document looks clean
    if len({rule.rule_id for rule in rules}) != len(rules):
        raise ValueError("Two rules have the same rule_id.")
    return rules


class RuleRetriever(Protocol):
    def rules_for(self, section: Section) -> list[Rule]: ...


class AllRules:
    """Return every rule for every section. Real retrieval can replace this later."""

    def __init__(self, rules: list[Rule]):
        self._rules = list(rules)

    def rules_for(self, section: Section) -> list[Rule]:
        return list(self._rules)
