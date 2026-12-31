"""Missing disclosures through the API, and documents from before they existed."""

import json
import sqlite3
from contextlib import closing

from app.absence.disclosures import load_disclosures
from app.llm.client import LLMError
from tests.test_absence import ADVICE, OPPOSITE, WordBackend, answers
from tests.test_agent import NO_FLAGS
from tests.test_api import APPROVE, REJECT, Api

NEWS = {"document_type": "NEWSLETTER", "filename": "news.txt"}
TEXT = f"Nadia Voss wrote this. {ADVICE} Nadia Voss says: {OPPOSITE}"


def make_api(tmp_path, *replies):
    return Api(tmp_path, backend=WordBackend(replies))


def test_missing_and_found_disclosures(tmp_path):
    api = make_api(tmp_path, NO_FLAGS, answers(DISC_03=ADVICE, DISC_09=None))
    document_id = api.upload(TEXT, known_names=["Nadia Voss"], **NEWS)
    assert api.get(document_id)["disclosures"] is None
    review = api.analyze(document_id).json()
    assert (review["analysis"], review["document_type"]) == ("complete", "NEWSLETTER")
    disclosures = review["disclosures"]
    assert disclosures["checked"] and disclosures["not_checked"] == []
    [card] = disclosures["missing"]
    assert (card["disclosure_id"], card["severity"]) == ("DISC-09", "HIGH")
    assert card["message"] == "This disclosure was not found in the document."
    assert card["closest_text"] == f"Nadia Voss says: {OPPOSITE}"  # the real name is back
    assert 0 < card["distance"] < 1
    assert [f["quote"] for f in disclosures["found"]] == [ADVICE]
    assert review["flags"] == [] and len(review["segments"]) == 1  # nothing is highlighted
    assert "1 required disclosure is missing." in review["summary"]
    assert api.list()[0]["number_of_missing_disclosures"] == 1
    # It is a flag for the officer. It does not decide or block anything.
    assert review["approval"] == {"possible": True, "needs_confirmation": False, "message": None}
    assert make_api(tmp_path).get(document_id) == review


def test_a_failed_quote_asks_the_officer_to_check(tmp_path):
    api = make_api(tmp_path, NO_FLAGS, answers(DISC_03=ADVICE, DISC_09="I made this up."))
    review = api.analyze(api.upload(TEXT, **NEWS)).json()
    [card] = review["disclosures"]["missing"]
    assert card["message"] == (
        "The AI could not prove this disclosure is present. Please check yourself."
    )
    assert "1 required disclosure could not be proven." in review["summary"]
    assert "missing" not in review["summary"]
    assert "made this up" not in json.dumps(review)


def test_unchecked_disclosures_need_a_confirmation(tmp_path):
    good = answers(DISC_03=ADVICE, DISC_09=None)
    api = make_api(tmp_path, NO_FLAGS, LLMError("x", 503), good)
    document_id = api.upload(TEXT, **NEWS)
    review = api.analyze(document_id).json()
    assert review["analysis"] == "incomplete"
    assert review["number_of_missing_disclosures"] is None  # not 0, which looks clean
    disclosures = review["disclosures"]
    assert disclosures["missing"] == disclosures["found"] == []
    assert [d["disclosure_id"] for d in disclosures["not_checked"]] == ["DISC-03", "DISC-09"]
    assert "were not checked" in disclosures["message"] and "not available" in disclosures["message"]
    assert api.decide(document_id, APPROVE).status_code == 409
    # A retry asks only what failed: the sections and the embeddings are in the cache.
    before = len(api.backend.received)
    assert api.analyze(document_id).json()["analysis"] == "complete"
    assert len(api.backend.received) == before + 1


def test_an_incomplete_approval_is_recorded(tmp_path):
    api = make_api(tmp_path, NO_FLAGS, LLMError("x", 503))
    document_id = api.upload(TEXT, **NEWS)
    api.analyze(document_id)
    decided = api.decide(document_id, {**APPROVE, "confirm_incomplete": True}).json()
    assert decided["decision"]["analysis_was_complete"] is False


def test_a_rate_limit_in_the_sections_stops_the_disclosure_calls(tmp_path):
    api = make_api(tmp_path, LLMError("x", 429))
    review = api.analyze(api.upload(TEXT, **NEWS)).json()
    assert len(api.backend.received) == 1
    assert not review["disclosures"]["checked"]


def test_other_needs_no_disclosures(tmp_path):
    api = make_api(tmp_path, NO_FLAGS)
    review = api.analyze(api.upload(TEXT, document_type="OTHER")).json()
    assert review["analysis"] == "complete" and review["number_of_missing_disclosures"] == 0
    assert review["disclosures"]["message"] == "This type of document needs no disclosures."


def test_the_document_type_must_be_given(tmp_path):
    api = make_api(tmp_path)
    response = api.http.post("/api/documents", json={"filename": "a.txt", "text": "Hello."})
    assert response.status_code == 422
    [problem] = response.json()["problems"]
    assert problem.startswith("document_type must be one of INVESTMENT_AGREEMENT")


def test_documents_from_before_this_change_still_open(tmp_path):
    api = make_api(tmp_path, NO_FLAGS, NO_FLAGS)
    waiting, decided = api.upload(), api.upload()
    for document_id in (waiting, decided):
        api.analyze(document_id)
    api.decide(decided, REJECT)
    # Turn the file into an old one: no column, and analyses without disclosures.
    with closing(sqlite3.connect(tmp_path / "review.db")) as db, db:
        for document_id, saved in db.execute("SELECT document_id, analysis FROM documents").fetchall():
            old = json.loads(saved)
            del old["disclosures"]
            db.execute("UPDATE documents SET analysis = ? WHERE document_id = ?",
                       (json.dumps(old), document_id))  # fmt: skip
        db.execute("ALTER TABLE documents DROP COLUMN document_type")

    api = make_api(tmp_path)
    assert len(api.list()) == 2
    review = api.get(waiting)
    assert review["document_type"] is None and review["analysis"] == "incomplete"
    assert "upload it again" in review["disclosures"]["message"]
    assert review["approval"]["needs_confirmation"]
    after = api.get(decided)
    assert after["status"] == "rejected"
    assert after["decision"]["analysis_was_complete"] is True  # the past is not rewritten
    # A new analysis works too, and still cannot check the disclosures.
    assert api.analyze(waiting).json()["analysis"] == "incomplete"
    assert make_api(tmp_path).get(waiting)["document_type"] is None  # a second start is fine


def test_the_saved_wording_is_shown_even_if_the_rules_change(tmp_path, monkeypatch):
    api = make_api(tmp_path, NO_FLAGS, answers(DISC_03=None, DISC_09=None))
    document_id = api.upload(TEXT, **NEWS)
    review = api.analyze(document_id).json()
    changed = [d.model_copy(update={"title": "New title"}) for d in load_disclosures()]
    monkeypatch.setattr("app.api.app.load_disclosures", lambda: changed)
    assert make_api(tmp_path).get(document_id) == review
