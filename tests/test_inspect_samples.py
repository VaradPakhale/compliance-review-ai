"""The sample runner, with the fake backend and no real waiting."""

import json

import pytest

from app.absence.disclosures import load_disclosures
from app.absence.result import DisclosureResult, FoundDisclosure, MissingDisclosure
from app.dev.inspect_samples import DATA, compare, compare_disclosures, mask_expected, run
from app.inspection.result import InspectionResult, SectionResult
from app.inspection.validator import Flag, Position
from app.llm.client import LLMError
from app.llm.fake_backend import FakeBackend
from app.masking.masker import mask_text
from tests.test_absence import WordBackend

JANE_TEXT = (DATA / "documents" / "investment_agreement_jane_smith.txt").read_text(encoding="utf-8")
JANE_MASKED = "We guarantee [CLIENT_1] an 18% annual return on investment without any market risk."


PRESENT = {
    "DISC-01": [
        "Investments held in the account can lose value, including the amount first invested.",
        "The value of the account can go down as well as up, and you may get back less than you put in.",
    ],
    "DISC-02": [
        "The annual account fee is 0.50% of the average account balance, charged in four equal "
        "parts at the end of each quarter."
    ],
    "DISC-03": [
        "This update describes recent market conditions and does not recommend buying or selling "
        "any investment."
    ],
}


class PerfectBackend(WordBackend):
    """Flag exactly the answer-key passages that are in the text it receives."""

    def complete(self, payload):
        self.received.append(payload)
        answers = json.loads((DATA / "expected.json").read_text(encoding="utf-8"))
        if "answers" in payload.response_schema["properties"]:
            return self.answer_disclosures(payload, answers)
        flags = [
            {**v, "passage": passage, "reason": "x", "severity": "LOW"}
            for answer in answers.values()
            for v in answer["violations"]
            if (passage := v["passage"].replace("Jane Smith", "[CLIENT_1]")) in payload.text
        ]
        return json.dumps({"flags": flags})

    def answer_disclosures(self, payload, answers):
        """Quote the known sentence if it was sent. These are the four present disclosures."""
        ids = [d.disclosure_id for d in load_disclosures() if d.disclosure_id in payload.instructions]
        found = {i: q for i in ids for q in PRESENT.get(i, []) if q in payload.text}
        return json.dumps({"answers": [
            {"disclosure_id": i, "made": i in found, "quote": found.get(i, "")} for i in ids
        ]})  # fmt: skip


def expected_jane():
    return mask_expected(
        json.loads((DATA / "expected.json").read_text(encoding="utf-8"))[
            "investment_agreement_jane_smith.txt"
        ]["violations"],
        JANE_TEXT,
        mask_text(JANE_TEXT),
    )


def result(*places, rule_id="FINRA-2210", status="checked"):
    flags = [
        Flag(
            rule_id=rule_id, severity="HIGH", reason="x", passage="some words",
            positions=(Position(masked_start=a, masked_end=b, original_start=a, original_end=b),),
        )
        for a, b in places
    ]  # fmt: skip
    section = SectionResult(start=0, end=156, status=status)
    return InspectionResult(document_id="d", flags=flags, sections=[section])


def test_expected_passage_is_masked_with_its_position():
    [item] = expected_jane()
    assert (item.start, item.end, item.passage) == (73, 156, JANE_MASKED)


@pytest.mark.parametrize(
    "found, outcomes",
    [
        (result((100, 120)), ["FOUND"]),
        (result((150, 160), (73, 80)), ["FOUND"]),
        (result((60, 73)), ["MISSED", "EXTRA"]),  # touching is not overlapping
        (result((73, 156), rule_id="MOCK-001"), ["MISSED", "EXTRA"]),
        (result(), ["MISSED"]),
        (result(status="not checked"), ["NOT CHECKED"]),
        (result(status="partly checked"), ["NOT CHECKED"]),
    ],
)
def test_compare(found, outcomes):
    assert [row[0] for row in compare(expected_jane(), found)] == outcomes


def test_run_with_perfect_answers(capsys):
    backend, waits = PerfectBackend(), []
    assert run(backend, pause=7, sleep=waits.append)
    output = capsys.readouterr().out
    assert "TOTAL for 6 of 6 documents" in output
    assert "FOUND           7" in output
    assert "MISSED          0" in output and "EXTRA           0" in output
    assert "MISSING OK      12" in output and "PRESENT OK      4" in output
    assert "MISSING WRONG   0" in output and "PRESENT WRONG   0" in output
    assert waits == [7] * (len(backend.received) - 1)  # a pause between calls only
    assert JANE_MASKED in output and "Jane Smith" not in output


@pytest.mark.parametrize(
    "expected, outcomes",
    [(["DISC-01"], ["MISSING OK", "PRESENT OK"]), (["DISC-02"], ["MISSING WRONG", "PRESENT WRONG"])],
)
def test_compare_disclosures(expected, outcomes):
    required = load_disclosures()[:2]
    missing = MissingDisclosure(
        disclosure_id="DISC-01", severity="HIGH", closest_text="x", start=0, end=1, distance=0.5
    )
    found = FoundDisclosure(disclosure_id="DISC-02", passage="x", start=0, end=1)
    result = DisclosureResult(
        document_type="BROCHURE", required=required, missing=[missing], found=[found]
    )
    assert [row[0] for row in compare_disclosures(expected, result)] == outcomes
    failed = DisclosureResult(document_type="BROCHURE", required=required, problem="AI_ERROR")
    assert [row[0] for row in compare_disclosures(expected, failed)] == ["UNCHECKED"] * 2


def test_every_run_makes_real_calls(capsys):
    first, second = PerfectBackend(), PerfectBackend()
    for backend in (first, second):
        run(backend, sleep=lambda seconds: None)
    assert len(first.received) == len(second.received) > 0


def test_run_stops_when_a_429_remains_after_the_retries(capsys):
    limit = LLMError("Gemini call failed (status 429).", 429)
    backend = FakeBackend(['{"flags": []}', limit, limit, limit, limit])
    assert not run(backend, sleep=lambda seconds: None)
    output = capsys.readouterr().out
    assert len(backend.received) == 5
    assert "Stopped by a rate limit" in output
    assert "TOTAL for 0 of 6 documents" in output


def test_run_continues_after_another_error(capsys):
    backend = FakeBackend([LLMError("Gemini call failed (status 400).", 400)])
    assert run(backend, sleep=lambda seconds: None)
    output = capsys.readouterr().out
    assert "status 400" in output
    assert "did not accept the request" in output and "could not be read" in output
