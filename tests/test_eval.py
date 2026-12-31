"""The evaluation command, offline: known answers, saved progress and a safe report."""

import json
import re
from collections import Counter
from pathlib import Path

import pytest

from app.absence.disclosures import load_disclosures, required_for
from app.absence.engine import AIAnswers
from app.dev.inspect_samples import Expected, mask_expected
from app.eval import runner
from app.eval.documents import DATA, NEW, ORIGINAL, Document, key_fingerprint, load_documents, load_notes
from app.eval.report import cells, table
from app.eval.runner import PROGRESS, prompt_version, run
from app.eval.score import DISCLOSURE, VIOLATION, Counts, Item, count, match
from app.inspection.rules import load_rules
from app.inspection.sections import split_sections
from app.inspection.validator import Flag, Position
from app.llm.client import EmbedPayload, LLMError, Payload
from app.masking.masker import mask_text
from tests.test_absence import WordBackend
from tests.test_inspect_samples import PRESENT

DOCUMENTS = load_documents()
NEW_DOCUMENTS = [d for d in DOCUMENTS if d.group == NEW]
SHEET = re.findall(
    r"^- `(.+?)` \*\*(DISC-\d+)\*\*: (.+)$",
    (DATA / "eval" / "present_disclosures.md").read_text(encoding="utf-8"),
    re.MULTILINE,
)
MASKED = {d.name: mask_text(d.text) for d in DOCUMENTS}


def masked_passages(name, pairs):
    """Turn (id, original sentence) pairs into (id, masked sentence) pairs."""
    [document] = [d for d in DOCUMENTS if d.name == name]
    items = [{"rule_id": i, "passage": p} for i, p in pairs]
    return [(e.rule_id, e.passage) for e in mask_expected(items, document.text, MASKED[name])]


VIOLATIONS = [
    pair
    for d in DOCUMENTS
    for pair in masked_passages(d.name, [(v["rule_id"], v["passage"]) for v in d.answer["violations"]])
]
MADE = [pair for name, i, s in SHEET for pair in masked_passages(name, [(i, s)])]
MADE += [(i, s) for i, sentences in PRESENT.items() for s in sentences]


class PerfectBackend(WordBackend):
    """Answers exactly as the answer key says. Set fail to make some calls fail."""

    def __init__(self, fail=lambda number, payload: None, **options):
        super().__init__(**options)
        self.fail = fail

    def check_failure(self, payload):
        if error := self.fail(len(self.received), payload):
            self.received.append(payload)
            raise error

    def embed(self, payload):
        self.check_failure(payload)
        return super().embed(payload)

    def complete(self, payload):
        self.check_failure(payload)
        self.received.append(payload)
        if payload.response_schema == AIAnswers.model_json_schema():
            return self.disclosures(payload)
        return json.dumps({"flags": self.flags(payload)})

    def flags(self, payload):
        return [
            {"rule_id": i, "passage": p, "reason": "Why.", "severity": "LOW"}
            for i, p in VIOLATIONS
            if p in payload.text
        ]

    def disclosures(self, payload):
        ids = [d.disclosure_id for d in load_disclosures() if f"\n{d.disclosure_id} " in payload.instructions]
        quotes = {i: s for i, s in MADE if s in payload.text.split("\n\n")}
        return json.dumps({"answers": [
            {"disclosure_id": i, "made": i in quotes, "quote": quotes.get(i, "")} for i in ids
        ]})  # fmt: skip


@pytest.fixture
def evaluate(tmp_path, monkeypatch, capsys):
    """Return a function that runs the command and returns (complete, report, printed text)."""
    # The word-count embeddings are cruder than real ones, so let the fake AI see every passage.
    monkeypatch.setattr("app.absence.engine.CLOSEST", 99)
    # Masking gives the same result every time, so do it once per document and not once per run.
    ready = {d.text: MASKED[d.name] for d in DOCUMENTS}
    monkeypatch.setattr(
        "app.llm.client.mask_text",
        lambda text, *args, **options: ready[text] if text in ready and not options
        else mask_text(text, *args, **options),
    )

    def go(backend, **options):
        path = tmp_path / "EVALUATION.md"
        complete = run(
            backend, sleep=lambda s: None, progress=tmp_path / "progress.db", report=path, **options
        )
        return complete, path.read_text(encoding="utf-8"), capsys.readouterr().out

    return go


def row(report, *start):
    """Return the numbers of the first table row that starts with these cells."""
    for line in report.splitlines():
        found = [c.strip() for c in line.strip("|").split("|")]
        if found[: len(start)] == list(start):
            return found[2:]
    raise AssertionError(start)


# --- The answer key ---


@pytest.mark.parametrize("document", NEW_DOCUMENTS, ids=lambda d: d.name)
def test_every_new_document_fits_its_key(document):
    text, answer = document.text, document.answer
    for violation in answer["violations"]:
        assert text.count(violation["passage"]) == 1
    for item in answer["pii"]:
        assert item["text"] in text
    assert all(term in text for term in answer["must_not_mask"])
    assert {v["rule_id"] for v in answer["violations"]} <= {r.rule_id for r in load_rules()}
    # Every required disclosure is either missing or has its sentence on the sheet.
    required = {d.disclosure_id for d in required_for(answer["document_type"], load_disclosures())}
    present = {i: s for name, i, s in SHEET if name == document.name}
    assert set(present) == required - set(answer["missing_disclosures"])
    assert set(answer["missing_disclosures"]) <= required
    assert all(text.count(sentence) == 1 for sentence in present.values())
    masked = MASKED[document.name].masked_text
    assert len(text) < 1200 and len(split_sections(masked)) == 1
    for item in answer["pii"]:
        assert re.sub(r"^(Mr|Ms)\. ", "", item["text"]) not in masked


def test_the_set_covers_every_rule_disclosure_and_type():
    assert (len(DOCUMENTS), len(NEW_DOCUMENTS)) == (24, 18)
    planted = Counter(v["rule_id"] for d in DOCUMENTS for v in d.answer["violations"])
    assert all(planted[r.rule_id] >= 3 for r in load_rules())
    for d in load_disclosures():
        relevant = [x.answer for x in DOCUMENTS if x.answer["document_type"] in d.document_types]
        missing = sum(d.disclosure_id in a["missing_disclosures"] for a in relevant)
        assert missing >= 3 and len(relevant) - missing >= 3
    assert len({d.answer["document_type"] for d in NEW_DOCUMENTS}) == 5
    assert sum(not d.answer["violations"] for d in NEW_DOCUMENTS) == 6
    assert sum(bool(d.answer["pii"]) for d in NEW_DOCUMENTS) == 6


def test_the_answer_key_is_frozen():
    """Fixed before the first real run. Do not update this to improve a score.

    To question a label, add it to "disputed" in data/eval/notes.json instead.
    """
    assert key_fingerprint(DOCUMENTS) == "f69f4b4692ed"


def test_the_notes_point_at_real_labels():
    keys = {d.name: d.answer for d in DOCUMENTS}
    notes = load_notes()
    assert len(notes["debatable"]) == 6  # four items: the memo is one item with three labels
    for note in notes["debatable"]:
        answer = keys[note["document"]]
        if "passage" in note:
            assert {"rule_id": note["id"], "passage": note["passage"]} in answer["violations"]
        else:
            assert note["id"] in answer["missing_disclosures"]
    assert all(d["document"] in keys and d["id"] and d["reason"] for d in notes["disputed"])


# --- Calculations ---


@pytest.mark.parametrize(
    "counts, precision, recall, shown",
    [
        (Counts(found=3, missed=1, false_positives=2, unchecked=5), 0.6, 0.75, ["60%", "75%"]),
        (Counts(), None, None, ["n/a", "n/a"]),
        (Counts(missed=2), None, 0, ["n/a", "0%"]),  # nothing was flagged
        (Counts(false_positives=2), 0, None, ["0%", "n/a"]),  # nothing was planted
        (Counts(unchecked=3), None, None, ["n/a", "n/a"]),  # unchecked is neither
    ],
)
def test_precision_and_recall(counts, precision, recall, shown):
    assert (counts.precision, counts.recall) == (precision, recall)
    assert cells(counts)[-2:] == shown
    assert counts.planted == counts.found + counts.missed + counts.unchecked


def test_count():
    outcomes = ["found", "found", "missed", "false positive", "unchecked"]
    items = [Item(VIOLATION, "R", o, "x") for o in outcomes]
    items.append(Item(DISCLOSURE, "D", "missed", "x", not_proven=True))
    assert count(items) == Counts(found=2, missed=2, false_positives=1, unchecked=1, not_proven=1)


def test_table():
    assert table(["A", "Long"], [["xyz", 1]]).splitlines() == [
        "| A   | Long |", "|-----|------|", "| xyz | 1    |",
    ]  # fmt: skip


# --- One-to-one matching ---


def planted(*places, rule_id="R"):
    return [Expected(rule_id, a, b, "x") for a, b in places]


def flags(*places, rule_id="R"):
    return [
        Flag(rule_id=rule_id, severity="LOW", reason="r", passage="p", positions=(
            Position(masked_start=a, masked_end=b, original_start=a, original_end=b),))
        for a, b in places
    ]  # fmt: skip


@pytest.mark.parametrize(
    "expected, found, pairs",
    [
        (planted((0, 10)), flags((5, 15)), {0: 0}),
        (planted((0, 10)), flags((10, 20)), {}),  # touching is not overlapping
        (planted((0, 10)), flags((0, 10), rule_id="OTHER"), {}),
        (planted((0, 10)), flags((0, 5), (5, 10)), {0: 0}),  # the second flag is left over
        (planted((0, 10), (10, 20)), flags((0, 20)), {0: 0}),  # one flag finds only one
        # The first violation must give up the first flag, so that both are found.
        (planted((0, 10), (20, 30)), flags((5, 25), (0, 4)), {0: 1, 1: 0}),
    ],
)
def test_matching_is_one_to_one(expected, found, pairs):
    assert match(expected, found) == pairs


# --- Whole runs ---


def test_a_perfect_run(evaluate):
    backend = PerfectBackend()
    complete, report, printed = evaluate(backend)
    assert complete and "INCOMPLETE" not in report + printed
    assert len(backend.received) == 70
    assert "24 documents. This run needs 70 AI calls" in printed
    assert row(report, "Combined", "Violations") == ["34", "34", "0", "0", "0", "100%", "100%"]
    assert row(report, "New documents", "Violations")[:2] == ["27", "27"]
    assert row(report, "Original samples", "Violations")[:2] == ["7", "7"]
    assert row(report, "New documents", "Missing disclosures")[:4] == ["25", "25", "0", "0"]
    assert row(report, "Original samples", "Missing disclosures")[:4] == ["12", "12", "0", "0"]
    assert "0 of 9 clean documents got a false alarm." in report
    for text in ("| Date", "fake-model", "fake-embed-model", prompt_version(), key_fingerprint(DOCUMENTS)):
        assert text in report
    for heading in ("## Every mistake", "## Disputed", "## Caveats", "## Public text hidden"):
        assert heading in report
    assert row(printed, "Combined", "Violations") == row(report, "Combined", "Violations")


def test_mistakes_are_counted_listed_and_marked(evaluate):
    class Flawed(PerfectBackend):
        def flags(self, payload):
            found = super().flags(payload)
            if "IRA" in payload.text:  # misses both violations, one of them debatable
                return []
            if "Alderwick" in payload.text:  # a false alarm in a clean document
                return [{"rule_id": "MOCK-007", "passage": "It is not right for everyone.",
                         "reason": "Sounds\nblanket.", "severity": "LOW"}]
            if "Copperleaf" in payload.text:  # an invented quote is discarded
                found[0]["passage"] = "This is not in the text."
            return found

        def disclosures(self, payload):
            reply = json.loads(super().disclosures(payload))
            for a in reply["answers"]:
                if "Saltmarsh" in payload.text and a["disclosure_id"] == "DISC-01":
                    a.update(made=True, quote="Every portfolio carries some risk")
                if "Winterbourne" in payload.text and a["disclosure_id"] == "DISC-02":
                    a.update(made=False, quote="")  # the fees were hidden from the AI
                if "Thornbury" in payload.text and a["disclosure_id"] == "DISC-09":
                    a.update(made=True, quote="I made this up.")  # really missing
                if "Hartwell" in payload.text and a["disclosure_id"] == "DISC-09":
                    a.update(made=True, quote="I made this up.")  # really there
            return json.dumps(reply)

    complete, report, _ = evaluate(Flawed())
    assert complete
    assert row(report, "New documents", "Violations") == ["27", "24", "3", "1", "0", "96%", "89%"]
    assert row(report, "New documents", "Missing disclosures") == ["25", "23", "2", "2", "0", "92%", "92%"]
    assert row(report, "Original samples", "Violations")[1] == "7"
    assert "1 of 9 clean documents got a false alarm." in report
    assert "discarded by our checks: 1 NOT_VERBATIM." in report
    assert "without a valid quote: 2." in report

    mistakes = report.split("## Every mistake")[1].split("\n## ")[0]
    lines = [line for line in mistakes.splitlines() if line.startswith("- `")]
    assert len(lines) == 8
    assert sorted(re.findall(r"`, (\S+) \*\*\(debatable\)", mistakes)) == ["DISC-01", "MOCK-001"]
    assert "The AI's reason: Sounds blanket." in mistakes
    [bond] = [line for line in lines if "bond_ladder" in line]
    assert "DISC-02" in bond
    assert "which may have caused this mistake" in mistakes.split(bond)[1].split("\n- `")[0]
    hidden = report.split("## Public text hidden")[1]
    for word in ("Ostrander Desk", "$15", "$60", "$20", "Marlinspike Notes", "Cobalt Fen"):
        assert word in hidden
    assert "Mistakes that this may have caused: 2." in hidden  # bond ladder and Cobalt Fen


def test_disputed_labels_are_listed_and_change_nothing(evaluate, monkeypatch):
    _, before, _ = evaluate(PerfectBackend())
    notes = load_notes()
    notes["disputed"] = [{"document": "newsletter_tax_season.txt", "id": "MOCK-005", "reason": "Boasting."}]
    monkeypatch.setattr(runner, "load_notes", lambda: notes)
    _, after, _ = evaluate(PerfectBackend())
    assert "- `newsletter_tax_season.txt`, MOCK-005: Boasting." in after
    assert row(after, "Combined", "Violations") == row(before, "Combined", "Violations")


# --- Saved progress ---

LIMIT = LLMError("Gemini call failed (status 429).", 429)


def test_a_usage_limit_stops_the_run_and_the_next_one_continues(evaluate):
    first = PerfectBackend(fail=lambda number, payload: LIMIT if number >= 30 else None)
    complete, report, printed = evaluate(first)
    assert not complete
    assert "**INCOMPLETE: do not use these scores as a result.**" in report.splitlines()[2]
    assert "documents were not reached" in report and "usage limit" in printed
    assert re.search(r"\| Complete +\| NO", report)
    planted = int(row(report, "Combined", "Violations")[0])
    assert 0 < planted < 34  # only the documents that were reached

    second = PerfectBackend()
    complete, report, printed = evaluate(second)
    assert complete and len(second.received) == 40  # 30 were saved, also in the unfinished document
    assert "needs 40 AI calls" in printed and "other 30 answers were saved" in printed
    assert "40 needed by this run, 30 answers saved by earlier runs" in report
    assert row(report, "Combined", "Violations")[:2] == ["34", "34"]

    third = PerfectBackend()
    assert evaluate(third)[0] and third.received == []


def test_unchecked_parts_are_never_correct_and_are_asked_again(evaluate):
    def fail(number, payload):
        if isinstance(payload, Payload) and "Bellwether" in payload.text:
            return LLMError("x", 400)
        if isinstance(payload, EmbedPayload) and "Thornbury" in payload.texts[0]:
            return LLMError("x", 400)

    complete, report, printed = evaluate(PerfectBackend(fail=fail))
    assert not complete and "INCOMPLETE" in report and "NOT fully checked" in printed
    assert "24 of 24 documents were reached" in report
    # Two violations in the first document. Its one missing disclosure, and two in the second.
    assert row(report, "New documents", "Violations") == ["27", "25", "0", "0", "2", "100%", "100%"]
    assert row(report, "New documents", "Missing disclosures")[:5] == ["25", "22", "0", "0", "3"]
    assert "> - `account_agreement_traditional_ira.txt`: 1 of 1 sections" in report
    assert "> - `newsletter_dividend_stocks.txt`: all disclosures" in report
    again = PerfectBackend()
    assert evaluate(again)[0] and len(again.received) == 4


def test_fresh_asks_everything_again(evaluate):
    evaluate(PerfectBackend())
    backend = PerfectBackend()
    evaluate(backend, fresh=True)
    assert len(backend.received) == 70


def change_rule(monkeypatch):
    first, *rest = load_rules()
    changed = [first.model_copy(update={"description": "New."}), *rest]
    monkeypatch.setattr(runner, "load_rules", lambda: changed)


def change_prompt(monkeypatch):
    from app.inspection import agent

    monkeypatch.setattr(agent, "INSTRUCTIONS", agent.INSTRUCTIONS + "New line.\n")


def change_disclosure(monkeypatch):
    changed = [d.model_copy(update={"description": "New."}) for d in load_disclosures()]
    monkeypatch.setattr(runner, "load_disclosures", lambda: changed)


def change_document(monkeypatch):
    changed = [
        Document(d.name, d.group, "New words. " + d.text, d.answer) if "bond" in d.name else d
        for d in DOCUMENTS
    ]
    monkeypatch.setattr(runner, "load_documents", lambda: changed)


@pytest.mark.parametrize(
    "change, options, calls",
    [
        (None, {"model_id": "other"}, 24 + 4 + 21),  # every section and every question
        (None, {"embed_model_id": "other"}, 21),  # the questions depend only on the passages
        (change_rule, {}, 28),
        (change_prompt, {}, 28),
        (change_disclosure, {}, 21),
        (change_document, {}, 3),  # only this document
    ],
)
def test_stale_progress_is_ignored(evaluate, monkeypatch, change, options, calls):
    evaluate(PerfectBackend())
    before = prompt_version()
    if change:
        change(monkeypatch)
    backend = PerfectBackend(**options)
    evaluate(backend)
    assert len(backend.received) == calls
    if change:
        assert (prompt_version() != before) == (change is not change_document)


# --- Privacy ---


def test_no_raw_pii_in_the_report_the_output_or_the_progress(evaluate, tmp_path):
    class Chatty(PerfectBackend):
        """Flags a lot, so that a lot of masked text is in the report."""

        def flags(self, payload):
            return [{"rule_id": "MOCK-004", "passage": p, "reason": p, "severity": "LOW"}
                    for p in payload.text.split("\n\n")]  # fmt: skip

    _, report, printed = evaluate(Chatty())
    stored = (tmp_path / "progress.db").read_bytes().decode("utf-8", "ignore")
    assert "[CLIENT_1]" in report and "[SSN_1]" in report
    assert "investment_agreement_[CLIENT_1].txt" in report
    for text in (report, printed, stored):
        assert "jane" not in text.lower()
        for d in DOCUMENTS:
            for item in d.answer["pii"]:
                assert re.sub(r"^(Mr|Ms)\. ", "", item["text"]) not in text


def test_a_report_with_raw_pii_is_not_written(evaluate, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(runner, "build_report", lambda run: "Signed by Priya Castellane.")
    with pytest.raises(RuntimeError, match="raw PERSON") as error:
        evaluate(PerfectBackend())
    assert "Castellane" not in str(error.value) + capsys.readouterr().out
    assert not (tmp_path / "EVALUATION.md").exists()


def test_the_evaluation_has_its_own_progress_file():
    assert PROGRESS.name == "eval_cache.db" and PROGRESS.parent.name == "var"


def test_npm_runs_the_same_command():
    package = json.loads((Path(__file__).resolve().parents[1] / "package.json").read_text())
    assert package["scripts"] == {"eval": ".venv/bin/python -m app.eval"}
    assert "dependencies" not in package
