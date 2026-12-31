"""Missing disclosures, with the offline fake backend."""

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from zlib import crc32

import pytest

from app.absence import engine as engine_module
from app.absence.disclosures import DocumentType, load_disclosures, required_for
from app.absence.engine import AbsenceEngine
from app.absence.passages import distance, split_passages
from app.absence.result import MESSAGES, DisclosureResult
from app.inspection.cache import InspectionCache
from app.llm.client import EmbedPayload, LLMError, MaskedLLMClient, Payload
from app.llm.fake_backend import FakeBackend
from app.masking.store import MappingStore

DATA = Path(__file__).resolve().parents[1] / "data"
EXPECTED = json.loads((DATA / "expected.json").read_text(encoding="utf-8"))
OPPOSITE = "Past performance guarantees future results."
REAL = "Past performance does not guarantee future results."
ADVICE = "Nothing here is a recommendation to buy or sell any investment."
FILLER = "Our office is open on weekdays. Coffee is free for visitors. The lift is slow today."


class WordBackend(FakeBackend):
    """Texts that share words get close embeddings, as with a real model."""

    def embed(self, payload):
        super().embed(payload)
        vectors = []
        for text in payload.texts:
            vector = [0.01] * 256
            for word in re.findall(r"\w+", text.lower()):
                vector[crc32(word.encode()) % 256] += 1.0
            vectors.append(vector)
        return vectors


def answers(**quotes):
    """answers(DISC_09="...") says made, with that quote. None says not made."""
    return json.dumps({"answers": [
        {"disclosure_id": i.replace("_", "-"), "made": q is not None, "quote": q or ""}
        for i, q in quotes.items()
    ]})  # fmt: skip


@pytest.fixture
def check(tmp_path):
    """Return a function that checks with a new engine but the same files on disk."""

    def run(text, *replies, document_type="NEWSLETTER", document_id="d", names=(), backend=None,
            disclosures=None, model_id="fake-model", embed_model_id="fake-embed", **options):  # fmt: skip
        backend = backend or WordBackend(replies, model_id=model_id, embed_model_id=embed_model_id)
        store = MappingStore(tmp_path / "masking.db")
        client = MaskedLLMClient(backend, store)
        client.mask_document(document_id, text, names)
        cache = InspectionCache(tmp_path / "cache.db")
        engine = AbsenceEngine(client, store, disclosures or load_disclosures(), cache)
        return engine.check(document_id, document_type, **options), backend.received

    return run


def ids(items):
    return [item.disclosure_id for item in items]


# --- The rules file ---


def test_the_disclosures_are_valid_and_say_they_are_mocks(tmp_path):
    source = (DATA / "rules" / "disclosures.json").read_text(encoding="utf-8")
    assert "Simplified mocks" in json.loads(source)["note"]
    disclosures = load_disclosures()
    assert len(disclosures) == 5
    [past] = [d for d in disclosures if d.disclosure_id == "DISC-09"]
    assert REAL in past.examples
    bad = tmp_path / "bad.json"
    for change in (("DISC-01", "DISC-02"), ("BROCHURE", "LEAFLET"), ('"title"', '"titel"')):
        bad.write_text(source.replace(*change), encoding="utf-8")
        with pytest.raises(ValueError):
            load_disclosures(bad)


@pytest.mark.parametrize(
    "document_type, required",
    [
        ("INVESTMENT_AGREEMENT", ["DISC-01", "DISC-02", "DISC-04", "DISC-09"]),
        ("ACCOUNT_AGREEMENT", ["DISC-01", "DISC-02", "DISC-04"]),
        ("NEWSLETTER", ["DISC-03", "DISC-09"]),
        ("BROCHURE", ["DISC-01", "DISC-02", "DISC-03", "DISC-04", "DISC-09"]),
        ("OTHER", []),
    ],
)
def test_required_by_type(document_type, required):
    assert ids(required_for(document_type, load_disclosures())) == required


@pytest.mark.parametrize("name", EXPECTED)
def test_the_answer_key_only_uses_disclosures_required_for_the_type(name):
    answer = EXPECTED[name]
    required = ids(required_for(answer["document_type"], load_disclosures()))
    assert set(answer["missing_disclosures"]) <= set(required)
    assert answer["missing_disclosures"] == sorted(set(answer["missing_disclosures"]))


# --- Passages and distance ---


def test_passages_are_exact_slices_without_repeats():
    text = 'Title\n\nMr. [CLIENT_1] paid 1.5%. He said "Yes." Then\nhe left!  \n\nTitle\n\nBye'
    passages = split_passages(text)
    assert [p.text for p in passages] == [
        "Title", "Mr. [CLIENT_1] paid 1.5%.", 'He said "Yes."', "Then\nhe left!", "Bye",
    ]  # fmt: skip
    assert all(text[p.start : p.end] == p.text for p in passages)


def test_distance():
    assert distance([1, 2], [2, 4]) == 0
    assert distance([1, 0], [0, 1]) == 1
    assert distance([1, 0], [-1, 0]) == 2


# --- Present and missing ---


def test_present_only_with_a_checked_quote(check):
    result, received = check(f"{FILLER} {REAL} {ADVICE}", answers(DISC_03=ADVICE, DISC_09=REAL))
    assert result.checked and result.missing == []
    assert [(f.disclosure_id, f.passage) for f in result.found] == [
        ("DISC-03", ADVICE), ("DISC-09", REAL),
    ]  # fmt: skip
    assert [type(p) for p in received] == [EmbedPayload, Payload]  # two calls in total


def test_missing_has_the_closest_text_and_its_distance(check):
    text = f"{FILLER} Past results were good. {ADVICE}"
    result, _ = check(text, answers(DISC_03=ADVICE, DISC_09=None))
    assert ids(result.found) == ["DISC-03"]
    [flag] = result.missing
    assert (flag.disclosure_id, flag.severity, flag.quote_failed) == ("DISC-09", "HIGH", False)
    assert flag.closest_text == text[flag.start : flag.end] == "Past results were good."
    assert 0 < flag.distance < 1


def test_the_opposite_meaning_is_close_but_missing(check):
    result, received = check(f"{FILLER} {OPPOSITE}", answers(DISC_03=None, DISC_09=None))
    flag = result.missing[1]
    assert flag.closest_text == OPPOSITE
    assert flag.distance < 0.4  # distance alone would have accepted it
    assert OPPOSITE in received[1].text  # so the AI could read it and refuse it
    assert "the opposite" in received[1].instructions


@pytest.mark.parametrize(
    "quote",
    [
        REAL,  # made up: not in this document
        "past performance guarantees future results.",  # one letter changed
        "guarantees future result",  # cuts a word
        "Past",  # one word
        "",
        "Coffee is free for visitors. The lift is slow today.",  # joined from two passages
    ],
)
def test_present_with_a_bad_quote_is_missing(check, quote):
    result, _ = check(f"{FILLER} {OPPOSITE}", answers(DISC_03=None, DISC_09=quote))
    assert result.found == []
    assert [(m.disclosure_id, m.quote_failed) for m in result.missing] == [
        ("DISC-03", False), ("DISC-09", True),
    ]  # fmt: skip


def test_a_short_quote_is_shown_with_its_whole_sentence(check):
    result, _ = check(f"{FILLER} {OPPOSITE}", answers(DISC_03=None, DISC_09="future results"))
    assert result.found[0].passage == OPPOSITE  # so the officer can see the mistake


def test_only_the_closest_passages_are_sent(check):
    text = " ".join(f"Room {n} has {n} chairs." for n in range(300)) + f" {REAL} {ADVICE}"
    result, received = check(text, answers(DISC_03=ADVICE, DISC_09=REAL))
    assert ids(result.found) == ["DISC-03", "DISC-09"]
    embeddings, [question] = received[:-1], received[-1:]
    assert sum(len(p.texts) for p in embeddings) == 302 + 4  # every passage and example, once
    assert len(embeddings) == 4
    assert len(question.text.split("\n\n")) <= 2 * engine_module.CLOSEST


# --- Document types ---


def test_nothing_is_sent_if_nothing_is_required(check):
    result, received = check(FILLER, document_type="OTHER")
    assert result.checked and result.required == [] and received == []


def test_a_document_without_a_type_is_not_checked(check):
    result, received = check(FILLER, document_type=None)
    assert not result.checked and result.problem == "NO_DOCUMENT_TYPE" and received == []
    assert not DisclosureResult().checked


# --- Failures: never found, never missing ---

GOOD = answers(DISC_03=ADVICE, DISC_09=None)
TEXT = f"{FILLER} {ADVICE}"


@pytest.mark.parametrize(
    "replies, problem, questions",
    [
        ([LLMError("x", 503)], "AI_UNAVAILABLE", 1),
        ([LLMError("x", 429)], "RATE_LIMITED", 1),
        ([LLMError("x", 400)], "AI_ERROR", 1),
        ([KeyError("Nadia Voss")], "INTERNAL_ERROR", 1),
        (["bad", "bad"], "BAD_JSON", 2),
        ([answers(DISC_09=REAL)] * 2, "BAD_JSON", 2),  # one disclosure has no answer
        ([GOOD.replace("DISC-03", "DISC-09")] * 2, "BAD_JSON", 2),  # two answers for one
        ([GOOD.replace("false", '"no"')] * 2, "BAD_JSON", 2),
        ([GOOD[:-1] + ', "approved": true}'] * 2, "BAD_JSON", 2),
    ],
)
def test_a_failed_question_is_not_checked(check, caplog, replies, problem, questions):
    result, received = check(TEXT, *replies)
    assert (result.problem, result.checked) == (problem, False)
    assert result.found == [] and result.missing == []
    assert ids(result.required) == ["DISC-03", "DISC-09"]
    assert len(received) == 1 + questions
    assert "Nadia" not in caplog.text
    assert problem in MESSAGES


@pytest.mark.parametrize(
    "answer, problem",
    [
        (LLMError("x", 503), "AI_UNAVAILABLE"),
        (LLMError("x", 429), "RATE_LIMITED"),
        ([[1.0, 2.0]], "AI_ERROR"),  # fewer embeddings than texts
        ([], "AI_ERROR"),
    ],
)
def test_a_failed_embedding_is_not_checked(check, answer, problem):
    class Broken(WordBackend):
        def embed(self, payload):
            super().embed(payload)
            if isinstance(answer, Exception):
                raise answer
            return answer

    result, received = check(TEXT, backend=Broken([GOOD]))
    assert (result.problem, result.found, result.missing) == (problem, [], [])
    assert len(received) == 1  # the AI is not asked


def test_a_blocked_request_is_not_checked(check):
    # The surname is a word in one of our own examples.
    result, received = check("Anna Nothing signed.", names=["Anna Nothing"])
    assert result.problem == "LEAK_BLOCKED" and received == []


def test_an_unreadable_reply_is_asked_for_once_more(check):
    result, received = check(TEXT, "bad", f"```json\n{GOOD}\n```")
    assert result.checked and len(received) == 3


def test_an_unknown_disclosure_is_dropped(check):
    result, _ = check(TEXT, answers(DISC_03=ADVICE, DISC_09=None, DISC_77=ADVICE))
    assert ids(result.found) + ids(result.missing) == ["DISC-03", "DISC-09"]


# --- Cache ---


def test_a_second_check_makes_no_calls(check):
    first, received = check(TEXT, GOOD)
    assert len(received) == 2
    assert check(TEXT) == (first, [])
    assert check(TEXT, limited=True) == (first, [])  # allowed after a 429
    again, received = check(TEXT, answers(DISC_03=None, DISC_09=None), fresh=True)
    assert len(received) == 2 and len(again.missing) == 2
    assert check(TEXT) == (again, [])


def test_nothing_is_sent_after_a_rate_limit(check):
    result, received = check(TEXT, GOOD, limited=True)
    assert result.problem == "RATE_LIMITED" and received == []


def test_failures_are_not_cached_but_good_embeddings_are(check):
    check(TEXT, "bad", "bad")
    result, received = check(TEXT, GOOD)
    assert result.checked and [type(p) for p in received] == [Payload]


def test_what_skips_the_cache(check, monkeypatch):
    def calls(**options):
        return [type(p) for p in check(TEXT, GOOD, **options)[1]]

    both = [EmbedPayload, Payload]
    assert calls() == both
    assert calls(document_id="other") == both
    assert calls(model_id="other") == [Payload]
    assert calls(embed_model_id="other") == [EmbedPayload]  # the same passages are the closest
    reworded = [d.model_copy(update={"description": "New."}) for d in load_disclosures()]
    assert calls(disclosures=reworded) == [Payload]
    monkeypatch.setattr(engine_module, "INSTRUCTIONS", engine_module.INSTRUCTIONS + "New line.\n")
    assert calls() == [Payload]


@pytest.mark.parametrize("damage", ["damaged", "[]", "[[1.0]]"])
def test_a_damaged_cache_is_asked_again_and_quotes_are_checked_again(check, tmp_path, damage):
    first, _ = check(TEXT, GOOD)

    def change(old, new):
        with closing(sqlite3.connect(tmp_path / "cache.db")) as db, db:
            db.execute("UPDATE replies SET reply = ? WHERE reply LIKE ?", (new, old))

    change("%", damage)
    result, received = check(TEXT, GOOD)
    assert result == first and len(received) == 2
    change("%answers%", answers(DISC_03="I made this up.", DISC_09=None))
    result, received = check(TEXT)
    assert received == [] and result.found == [] and result.missing[0].quote_failed


# --- Privacy ---


@pytest.mark.parametrize("name", EXPECTED)
def test_no_pii_in_payloads_results_or_the_cache(check, tmp_path, name):
    text = (DATA / "documents" / name).read_text(encoding="utf-8")
    kind = EXPECTED[name]["document_type"]
    required = required_for(kind, load_disclosures())
    reply = answers(**{d.disclosure_id.replace("-", "_"): None for d in required})
    result, received = check(text, reply, document_type=kind, document_id=name)
    assert result.checked and len(received) == (2 if required else 0)
    path = tmp_path / "cache.db"
    stored = path.read_bytes().decode("utf-8", "ignore") if path.exists() else ""
    everything = stored + result.model_dump_json() + "".join(
        p.text + p.instructions if isinstance(p, Payload) else "\n".join(p.texts) for p in received
    )
    for item in EXPECTED[name]["pii"]:
        assert re.sub(r"^(Mr|Ms)\. ", "", item["text"]) not in everything


def test_the_type_list_is_the_one_in_the_brief():
    assert set(DocumentType.__args__) == {
        "INVESTMENT_AGREEMENT", "ACCOUNT_AGREEMENT", "NEWSLETTER", "BROCHURE", "OTHER",
    }  # fmt: skip
