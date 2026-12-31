"""The lookup of similar past documents, with the offline fake backend."""

import json
import sqlite3
from contextlib import closing

import pytest

from app.absence.disclosures import load_disclosures
from app.absence.engine import TASK, AbsenceEngine
from app.inspection.cache import InspectionCache
from app.llm.client import MAX_EMBED_TEXTS, LeakBlocked, LLMError, MaskedLLMClient
from app.masking.store import MappingStore
from app.precedent.lookup import MAX_NEW, WEAK_BELOW, Document, Match, PrecedentLookup, average
from tests.test_absence import WordBackend

NOW = "Coffee is free. The lift is slow. Visitors are welcome."
LIKE_1 = "Coffee is free. The lift is slow. Visitors are late."
LIKE_2 = "Coffee is free. The lift is broken. Dogs bark."
LIKE_3 = "Coffee is cold. Birds sing. Dogs bark."
LIKE_4 = "Markets fell sharply. Birds sing. Dogs bark."


class Backend(WordBackend):
    """Embedding calls whose text holds a key of `errors` fail with that error."""

    errors: dict = {}

    def embed(self, payload):
        vectors = super().embed(payload)
        for word, error in self.errors.items():
            if any(word in text for text in payload.texts):
                raise error
        return vectors


class Setup:
    def __init__(self, folder, embed_model_id="fake-embed"):
        self.backend = Backend(embed_model_id=embed_model_id)
        self.store = MappingStore(folder / "masking.db")
        self.client = MaskedLLMClient(self.backend, self.store)
        self.sentences = InspectionCache(folder / "cache.db")
        averages = InspectionCache(folder / "averages.db")
        disclosures = load_disclosures()
        self.engine = AbsenceEngine(self.client, self.store, disclosures, self.sentences)
        self.lookup = PrecedentLookup(
            self.client, self.store, disclosures, self.sentences, averages
        )

    def add(self, text, document_type="OTHER"):
        """The id is the text itself, so the tests are easy to read."""
        self.client.mask_document(text, text)
        return Document(text, document_type)

    def find(self, *past, current=NOW):
        return self.lookup.find(self.add(current), [self.add(p) for p in past])

    @property
    def calls(self):
        return len(self.backend.received)


@pytest.fixture
def setup(tmp_path):
    return Setup(tmp_path)


def ids(found):
    return [m.document_id for m in found.closest]


# --- Which documents, and in what order ---


def test_the_three_closest_come_best_first(setup):
    found = setup.find(LIKE_4, LIKE_2, LIKE_1, LIKE_3)
    assert ids(found) == [LIKE_1, LIKE_2, LIKE_3]
    scores = [m.similarity for m in found.closest]
    assert scores == sorted(scores, reverse=True) and 0 < scores[2] < scores[0] < 1
    assert found.not_compared == 0


def test_the_same_text_scores_one_and_a_tie_keeps_the_given_order(setup):
    same = [Document(name, "OTHER") for name in ("b", "a")]
    for document in same:
        setup.client.mask_document(document.document_id, NOW)
    found = setup.lookup.find(setup.add(NOW), same)
    assert [(m.document_id, m.similarity) for m in found.closest] == [("b", 1.0), ("a", 1.0)]


def test_fewer_than_three(setup):
    assert ids(setup.find(LIKE_2, LIKE_1)) == [LIKE_1, LIKE_2]


def test_nothing_to_compare_with_makes_no_call(setup):
    current = setup.add(NOW)
    for decided in ([], [current]):  # a document is never its own precedent
        found = setup.lookup.find(current, decided)
        assert (found.closest, found.not_compared) == ([], 0)
    assert setup.calls == 0


def test_the_weak_limit():
    assert Match("d", 0.969).weak and Match("d", 0.94).weak
    assert not Match("d", WEAK_BELOW).weak and WEAK_BELOW == 0.97


def test_every_sentence_counts_the_same():
    assert average([[10.0, 0.0], [0.0, 1.0]]) == [0.5, 0.5]


# --- Few calls ---


def test_one_call_for_each_document_and_then_none(setup, tmp_path):
    first = setup.find(LIKE_1, LIKE_2)
    assert setup.calls == 3
    assert setup.find(LIKE_1, LIKE_2) == first and setup.calls == 3
    again = Setup(tmp_path)  # after a restart
    assert again.find(LIKE_1, LIKE_2) == first and again.calls == 0
    other = Setup(tmp_path, embed_model_id="new-model")  # scores of two models never mix
    assert other.find(LIKE_1, LIKE_2) == first and other.calls == 3


def test_embeddings_of_the_disclosure_check_are_reused(setup):
    now, past = setup.add(NOW, "NEWSLETTER"), setup.add(LIKE_1, "BROCHURE")
    for document in (now, past):
        setup.engine.check(*document)
    before = setup.calls
    reused = setup.lookup.find(now, [past])
    assert setup.calls == before
    # The same score as with its own calls, so the two ways can be compared with each other.
    fresh = setup.lookup.find(Document(NOW, None), [Document(LIKE_1, None)])
    assert fresh == reused


def test_a_long_document_is_one_request_with_sentences_from_all_of_it(setup):
    long = " ".join(f"Sentence number {n} is here." for n in range(MAX_EMBED_TEXTS * 2 + 50))
    setup.find(long)
    sent = setup.backend.received[1].texts
    assert setup.calls == 2 and len(sent) <= MAX_EMBED_TEXTS
    assert sent[0] == "Sentence number 0 is here." and "number 249" in sent[-1]
    assert setup.backend.received[1].task == TASK


@pytest.mark.parametrize("damage", ["damaged", "[]", '["x"]'])
def test_a_damaged_entry_is_worked_out_again(setup, tmp_path, damage):
    first = setup.find(LIKE_1)
    with closing(sqlite3.connect(tmp_path / "averages.db")) as db, db:
        db.execute("UPDATE replies SET reply = ?", (damage,))
    assert setup.find(LIKE_1) == first


# --- Documents decided before this feature existed ---


def test_older_documents_are_embedded_a_few_at_a_time(setup):
    past = [f"Old document {n}. Coffee is free." for n in range(MAX_NEW + 2)]
    first = setup.find(*past)
    assert setup.calls == 1 + MAX_NEW and first.not_compared == 2
    assert len(first.closest) == 3
    second = setup.find(*past)
    assert setup.calls == 1 + len(past) and second.not_compared == 0


def test_a_document_without_a_type_works(setup):
    assert ids(setup.lookup.find(setup.add(NOW, None), [setup.add(LIKE_1, None)])) == [LIKE_1]


# --- Failures ---


def test_without_the_current_document_the_lookup_fails(setup):
    setup.backend.errors = {"Visitors are welcome": LLMError("x", 503)}
    with pytest.raises(LLMError):
        setup.find(LIKE_1)
    assert setup.calls == 1  # no past document was sent for nothing


@pytest.mark.parametrize(
    "error, more_calls",
    [(LLMError("x", 429), 0), (LLMError("x", 503), 0), (LLMError("x", 400), 1), (LeakBlocked("x"), 1)],
)
def test_one_bad_past_document_does_not_hide_the_others(setup, error, more_calls):
    setup.find(LIKE_1)
    before = setup.calls
    setup.backend.errors = {"Markets": error}
    found = setup.find(LIKE_4, LIKE_1, LIKE_2)
    # After "slow down" or "not available" nothing more is sent, but saved ones still count.
    assert setup.calls == before + 1 + more_calls
    assert ids(found) == [LIKE_1, LIKE_2][: 1 + more_calls]
    assert found.not_compared == 2 - more_calls


def test_a_past_document_that_cannot_be_read_is_skipped(setup, caplog):
    found = setup.lookup.find(setup.add(NOW), [Document("Nadia Voss", None), setup.add(LIKE_1)])
    assert ids(found) == [LIKE_1] and found.not_compared == 1
    assert "MappingNotFound" in caplog.text and "Voss" not in caplog.text


# --- Masking ---


def test_only_masked_text_is_sent_and_only_numbers_are_saved(setup, tmp_path):
    text = "Agreement for Nadia Voss, SSN 912-44-7086. Coffee is free."
    setup.find(text, current="Omar Haddad likes coffee. Write to omar@example.com.")
    sent = json.dumps([p.texts for p in setup.backend.received])
    assert "[CLIENT_1]" in sent and "[SSN_1]" in sent
    stored = (tmp_path / "averages.db").read_bytes().decode("utf-8", "ignore")
    for word in ("Voss", "912-44-7086", "Haddad", "omar@"):
        assert word not in sent and word not in stored
    assert "Coffee" not in stored and "CLIENT" not in stored
