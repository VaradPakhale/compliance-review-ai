"""Saving and loading. Every test uses a temporary database, never var/."""

import stat

import pytest

from app.masking.masker import mask_text, restore_text
from app.masking.store import MappingNotFound, MappingStore

TEXT = "Jane Roe has SSN: 912447086 and a balance of $5,000."


@pytest.fixture
def store(tmp_path):
    return MappingStore(tmp_path / "private" / "masking.db")


def test_a_new_store_object_can_restore_the_document(store):
    result = mask_text(TEXT)
    store.save("doc-1", result)
    mapping, spans = MappingStore(store.path).load("doc-1")
    assert mapping == result.mapping
    assert spans == result.spans
    assert restore_text(result.masked_text, spans) == TEXT


def test_saving_again_replaces_and_documents_stay_separate(store):
    store.save("doc-1", mask_text(TEXT))
    store.save("doc-2", mask_text("Ivan Mercer signed."))
    store.save("doc-1", mask_text("Helen Price signed."))
    assert store.load("doc-1")[0] == {"[CLIENT_1]": "Helen Price"}
    assert store.load("doc-2")[0] == {"[CLIENT_1]": "Ivan Mercer"}


def test_only_the_owner_can_read_the_database(store):
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    assert stat.S_IMODE(store.path.parent.stat().st_mode) == 0o700


def test_missing_document_error_does_not_show_the_id(store):
    # A file name used as an id can contain a client's name.
    with pytest.raises(MappingNotFound) as error:
        store.load("agreement_jane_roe.txt")
    assert "jane_roe" not in str(error.value)


def test_loaded_spans_hide_raw_values_in_repr(store):
    store.save("doc-1", mask_text(TEXT))
    _, spans = store.load("doc-1")
    assert "Roe" not in repr(spans) and "912447086" not in repr(spans)
