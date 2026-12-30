"""Caching of AI replies, with the offline fake backend."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.inspection import agent as agent_module
from app.inspection.agent import InspectionAgent
from app.inspection.cache import InspectionCache, make_key
from app.inspection.rules import AllRules, load_rules
from app.llm.client import LLMError, MaskedLLMClient
from app.llm.fake_backend import FakeBackend
from app.masking.store import MappingStore

DATA = Path(__file__).resolve().parents[1] / "data"
NO_FLAGS = '{"flags": []}'
TEXT = "\n\n".join("Plain words. " * 60 + f"Part {n} is risk-free." for n in ("one", "two", "three"))


def reply(passage, **changes):
    flag = {"passage": passage, "rule_id": "FINRA-2210", "reason": "Why.", "severity": "LOW"}
    return json.dumps({"flags": [{**flag, **changes}]})


GOOD = [reply(f"Part {n} is risk-free.") for n in ("one", "two", "three")]


@pytest.fixture
def inspect(tmp_path):
    """Return a function that inspects with a new agent but the same files on disk."""

    def run(*replies, text=TEXT, document_id="d", rules=None, model_id="fake-model", fresh=False):
        backend = FakeBackend(replies, model_id=model_id)
        store = MappingStore(tmp_path / "masking.db")
        agent = InspectionAgent(
            MaskedLLMClient(backend, store),
            store,
            AllRules(rules or load_rules()),
            InspectionCache(tmp_path / "cache.db"),
        )
        return agent.inspect(document_id, text, fresh=fresh), len(backend.received)

    return run


def rows(tmp_path):
    with closing(sqlite3.connect(tmp_path / "cache.db")) as db:
        return db.execute("SELECT * FROM replies").fetchall()


def test_a_second_run_makes_no_calls(inspect):
    first, calls = inspect(*GOOD)
    assert calls == 3 and len(first.flags) == 3
    again, calls = inspect()
    assert calls == 0
    assert again == first


def test_only_failed_sections_are_called_again(inspect):
    first, _ = inspect(GOOD[0], LLMError("down", 503), GOOD[2])
    assert [s.status for s in first.sections] == ["checked", "not checked", "checked"]
    second, calls = inspect(GOOD[1])
    assert calls == 1
    assert second.complete and len(second.flags) == 3


def test_failures_are_never_cached(inspect, tmp_path):
    bad_flag = reply("Part three is risk-free.", severity="AWFUL")
    inspect("bad", "bad", LLMError("no", 400), bad_flag)
    assert rows(tmp_path) == []


@pytest.mark.parametrize("field, value", [("description", "New."), ("severity", "LOW"), ("title", "T")])
def test_changing_a_rule_skips_the_cache(inspect, field, value):
    inspect(*GOOD)
    first, *rest = load_rules()
    assert inspect(*GOOD, rules=[first.model_copy(update={field: value}), *rest])[1] == 3


def test_changing_the_model_the_prompt_or_the_document_skips_the_cache(inspect, monkeypatch):
    inspect(*GOOD)
    assert inspect(*GOOD, model_id="other")[1] == 3
    assert inspect(*GOOD, document_id="other")[1] == 3
    monkeypatch.setattr(agent_module, "INSTRUCTIONS", agent_module.INSTRUCTIONS + "\nNew line.\n")
    assert inspect(*GOOD)[1] == 3


def test_changing_the_schema_changes_the_key():
    assert make_key("d", "i", {"a": 1}, "m", "s") != make_key("d", "i", {"a": 2}, "m", "s")


def test_a_fresh_run_calls_the_ai_and_replaces_the_cache(inspect):
    inspect(*GOOD)
    fresh, calls = inspect(NO_FLAGS, NO_FLAGS, NO_FLAGS, fresh=True)
    assert calls == 3 and fresh.flags == []
    after, calls = inspect()
    assert calls == 0 and after.flags == []


def test_cached_flags_are_validated_again(inspect, tmp_path):
    inspect(*GOOD)
    # Someone edits the cache: one made-up quote, one damaged entry.
    with closing(sqlite3.connect(tmp_path / "cache.db")) as db, db:
        db.execute("UPDATE replies SET reply = ? WHERE reply LIKE '%one%'", (reply("I made this up."),))
        db.execute("UPDATE replies SET reply = 'damaged' WHERE reply LIKE '%two%'")
    result, calls = inspect(GOOD[1])
    assert calls == 1  # only the damaged entry
    assert result.sections[0].discarded == {"NOT_VERBATIM": 1}
    assert [f.passage for f in result.flags] == ["Part two is risk-free.", "Part three is risk-free."]


def test_after_a_rate_limit_the_cache_still_works_but_nothing_is_sent(inspect):
    inspect(LLMError("x", 503), LLMError("x", 503), GOOD[2])
    result, calls = inspect(LLMError("limit", 429), GOOD[1])
    assert calls == 1
    assert [s.problem for s in result.sections] == ["RATE_LIMITED", "RATE_LIMITED", None]
    assert [f.passage for f in result.flags] == ["Part three is risk-free."]


def test_a_broken_cache_does_not_stop_the_inspection(inspect, tmp_path, caplog):
    (tmp_path / "cache.db").write_text("this is not a database, " * 50)
    result, calls = inspect(*GOOD)
    assert calls == 3 and result.complete
    assert "Inspection cache not read: DatabaseError" in caplog.text


def test_no_raw_pii_in_the_cache(inspect, tmp_path):
    expected = json.loads((DATA / "expected.json").read_text(encoding="utf-8"))
    for name, answer in expected.items():
        text = (DATA / "documents" / name).read_text(encoding="utf-8")
        inspect(text=text, document_id=name)  # masks it, but the default fake reply is bad
        saved = MappingStore(tmp_path / "masking.db").load(name)
        # The AI quotes a lot of the masked text, tokens included.
        inspect(*[reply(saved.masked_text[:1000])] * 9, text=text, document_id=name)
    stored = (tmp_path / "cache.db").read_bytes().decode("utf-8", "ignore")
    assert "[CLIENT_1]" in stored and len(rows(tmp_path)) >= len(expected)
    for name, answer in expected.items():
        assert name not in stored
        for item in answer["pii"]:
            assert item["text"] not in stored
            assert item["text"].removeprefix("Mr. ").removeprefix("Ms. ") not in stored


def test_the_cache_file_is_private(inspect, tmp_path):
    inspect(*GOOD)
    assert (tmp_path / "cache.db").stat().st_mode & 0o777 == 0o600
