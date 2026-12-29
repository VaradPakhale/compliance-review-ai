"""Check the masker against the answer key for every sample document."""

import json
import re
from pathlib import Path

import pytest

from app.masking.masker import mask_text, restore_text

DATA = Path(__file__).resolve().parents[1] / "data"
EXPECTED = json.loads((DATA / "expected.json").read_text(encoding="utf-8"))


def read(name: str) -> str:
    # newline="" stops Python from changing line endings.
    with open(DATA / "documents" / name, encoding="utf-8", newline="") as f:
        return f.read()


def test_every_document_is_in_the_answer_key():
    assert {p.name for p in (DATA / "documents").iterdir()} == set(EXPECTED)


@pytest.mark.parametrize("name", EXPECTED)
def test_no_pii_remains(name):
    masked = mask_text(read(name)).masked_text
    for item in EXPECTED[name]["pii"]:
        # The title may stay, so "Mr. Hayes" is checked as "Hayes".
        value = re.sub(r"^(Mr|Mrs|Ms|Dr)\. ", "", item["text"])
        assert value not in masked


@pytest.mark.parametrize("name", EXPECTED)
def test_each_pii_item_gets_the_right_type(name):
    spans = mask_text(read(name)).spans
    found = {(s.type, s.original) for s in spans}
    for item in EXPECTED[name]["pii"]:
        value = re.sub(r"^(Mr|Mrs|Ms|Dr)\. ", "", item["text"])
        assert (item["type"], value) in found


@pytest.mark.parametrize("name", EXPECTED)
def test_required_terms_survive(name):
    text = read(name)
    masked = mask_text(text).masked_text
    for term in EXPECTED[name]["must_not_mask"]:
        assert masked.count(term) == text.count(term) > 0


@pytest.mark.parametrize("name", [n for n in EXPECTED if not EXPECTED[n]["pii"]])
def test_documents_without_pii_are_unchanged(name):
    text = read(name)
    assert mask_text(text).masked_text == text


@pytest.mark.parametrize("name", EXPECTED)
def test_restore_is_exact(name):
    text = read(name)
    result = mask_text(text)
    assert restore_text(result.masked_text, result.spans) == text
