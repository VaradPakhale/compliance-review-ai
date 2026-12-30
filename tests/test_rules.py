"""Loading the rules file."""

import json

import pytest

from app.inspection.rules import AllRules, load_rules
from app.inspection.sections import Section

RULE = {"rule_id": "R-1", "title": "T", "description": "D", "severity": "HIGH"}


def test_real_rules_load_and_every_section_gets_all_of_them():
    rules = load_rules()
    assert len(rules) == 10
    assert AllRules(rules).rules_for(Section(0, "Any text.")) == rules


@pytest.mark.parametrize(
    "content",
    [
        [],
        {"rules": [RULE]},
        [RULE, RULE],
        [{**RULE, "rule_id": " "}],
        [{**RULE, "severity": "BAD"}],
        [{**RULE, "extra": 1}],
        [{"rule_id": "R-1"}],
    ],
)
def test_a_bad_rules_file_is_rejected(tmp_path, content):
    path = tmp_path / "rules.json"
    path.write_text(json.dumps(content), encoding="utf-8")
    with pytest.raises(ValueError):
        load_rules(path)
