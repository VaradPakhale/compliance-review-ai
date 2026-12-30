"""The gateway, using the offline fake backend."""

import ast
from pathlib import Path

import pytest
from pydantic import BaseModel

from app.llm.client import DocumentAlreadyMasked, LeakBlocked, MaskedLLMClient
from app.llm.fake_backend import FakeBackend
from app.masking.masker import restore_text, unmask_text
from app.masking.store import MappingStore

ROOT = Path(__file__).resolve().parents[1]
DOCUMENTS = sorted((ROOT / "data" / "documents").iterdir())


@pytest.fixture
def backend():
    return FakeBackend(replies=["[CLIENT_1] looks fine."])


@pytest.fixture
def store(tmp_path):
    return MappingStore(tmp_path / "masking.db")


@pytest.fixture
def gateway(backend, store):
    return MaskedLLMClient(backend, store)


def sent(backend) -> str:
    return backend.received[-1].text


# --- Basics ---


def test_complete_masks_saves_and_returns_the_masked_reply(gateway, backend, store):
    reply = gateway.complete("d", "Check this.", "Nadia Voss has a balance of $620.")
    assert reply == "[CLIENT_1] looks fine."
    assert sent(backend) == "[CLIENT_1] has a balance of [AMOUNT_1]."
    assert backend.received[0].instructions == "Check this."
    assert unmask_text(reply, store.load("d").mapping) == "Nadia Voss looks fine."


def test_embed_masks_the_text(gateway, backend):
    assert gateway.embed("d", "Nadia Voss signed.") == [0.1, 0.2, 0.3]
    assert sent(backend) == "[CLIENT_1] signed."


def test_known_names_work_on_first_masking_only(gateway, backend):
    gateway.complete("d", "", "Sri Wahyuni signed.", known_names=["Sri Wahyuni"])
    assert sent(backend) == "[CLIENT_1] signed."
    with pytest.raises(DocumentAlreadyMasked):
        gateway.complete("d", "", "Sri Wahyuni left.", known_names=["Sri Wahyuni"])


def test_same_document_can_be_masked_again_but_changed_text_cannot(gateway):
    first = gateway.mask_document("d", "Nadia Voss signed.")
    assert gateway.mask_document("d", "Nadia Voss signed.") == first
    with pytest.raises(DocumentAlreadyMasked):
        gateway.mask_document("d", "Omar Haddad signed.")


def test_repeat_masking_accepts_only_the_same_known_names(gateway):
    text = "Sri Wahyuni met Nadia Voss."
    names = ["Sri Wahyuni", "Nadia Voss"]
    first = gateway.mask_document("d", text, names)
    # Order, case and extra spaces do not matter.
    assert gateway.mask_document("d", text, ["nadia  voss ", " SRI Wahyuni"]) == first
    assert gateway.mask_document("d", text) == first
    for other in (["Sri Wahyuni"], [*names, "Omar Haddad"], ["Sri Wahyuni", "Nadia Vos"]):
        with pytest.raises(DocumentAlreadyMasked):
            gateway.mask_document("d", text, other)
    # The same names do not allow a different text.
    with pytest.raises(DocumentAlreadyMasked):
        gateway.mask_document("d", text + " Bye.", names)


def test_names_cannot_be_added_to_a_document_masked_without_them(gateway):
    gateway.mask_document("d", "Sri Wahyuni signed.")
    with pytest.raises(DocumentAlreadyMasked):
        gateway.mask_document("d", "Sri Wahyuni signed.", ["Sri Wahyuni"])


# --- Sections and tokens ---


@pytest.mark.parametrize("path", DOCUMENTS, ids=lambda p: p.name)
def test_every_masked_paragraph_is_sent_unchanged(gateway, backend, path):
    masked = gateway.mask_document("d", path.read_text(encoding="utf-8"))
    paragraphs = masked.split("\n\n")
    for paragraph in paragraphs:
        gateway.complete("d", "Check this.", paragraph)
        gateway.embed("d", paragraph)
    assert [p.text for p in backend.received] == [p for p in paragraphs for _ in range(2)]


def test_raw_sections_keep_the_same_tokens(gateway, backend, store):
    gateway.mask_document("d", "Omar Haddad and Nadia Voss signed.")
    gateway.complete("d", "", "Ms. Voss called. Later Emil Brandt wrote to Mr. Haddad.")
    assert sent(backend) == "Ms. [CLIENT_2] called. Later [CLIENT_3] wrote to Mr. [CLIENT_1]."
    gateway.complete("d", "", "Emil Brandt left.")
    assert sent(backend) == "[CLIENT_3] left."
    # The saved document text still belongs to the whole document.
    saved = store.load("d")
    assert restore_text(saved.masked_text, saved.spans) == "Omar Haddad and Nadia Voss signed."


def test_section_mixing_our_tokens_and_raw_text(gateway, backend):
    gateway.mask_document("d", "Omar Haddad and Nadia Voss signed.")
    gateway.complete("d", "", "Note: [CLIENT_1] met Nadia Voss and Emil Brandt.")
    assert sent(backend) == "Note: [CLIENT_1] met [CLIENT_2] and [CLIENT_3]."


def test_token_text_in_the_original_is_never_issued(gateway, backend, store):
    gateway.mask_document("d", "Template [CLIENT_1]. Omar Haddad signed.")
    gateway.complete("d", "", "Template [CLIENT_1] again, says Nadia Voss.")
    assert sent(backend) == "Template [CLIENT_1] again, says [CLIENT_3]."
    assert set(store.load("d").mapping) == {"[CLIENT_2]", "[CLIENT_3]"}


@pytest.mark.parametrize(
    "text, masked",
    [
        ("Nadia Voss paid $500.\n\nA trade costs $500 or $500,000.",
         "[CLIENT_1] paid [AMOUNT_1].\n\nA trade costs [AMOUNT_1] or $500,000."),
        ("Nadia Voss owns Voss Advisors.", "[CLIENT_1] owns [CLIENT_1] Advisors."),
        ("SSN: 912-44-7086. Reference 912447086.", "SSN: [SSN_1]. Reference [SSN_1]."),
    ],
)  # fmt: skip
def test_every_use_of_a_saved_value_is_masked_and_restores(gateway, store, text, masked):
    assert gateway.mask_document("d", text) == masked
    saved = store.load("d")
    assert restore_text(saved.masked_text, saved.spans) == text


# --- Final guard ---


class Form(BaseModel):
    """Answer about Nadia Voss."""

    answer: str


@pytest.mark.parametrize(
    "instructions, schema, message",
    [
        ("Is NADIA VOSS mentioned?", None, "PERSON in instructions"),
        # Only the short form "Voss" from "Ms. Voss".
        ("Look for Voss.", None, "PERSON in instructions"),
        ("Find 912447086.", None, "SSN in instructions"),
        ("Find $620.", None, "AMOUNT in instructions"),
        ("", {"properties": {"Voss": {}}}, "PERSON in response_schema"),
        ("", Form, "PERSON in response_schema"),
    ],
)
def test_guard_blocks_raw_values(gateway, backend, instructions, schema, message):
    text = "Nadia Voss, SSN: 912-44-7086, paid $620. Ms. Voss left."
    with pytest.raises(LeakBlocked) as error:
        gateway.complete("d", instructions, text, schema)
    assert str(error.value) == f"Call blocked: {message}"
    assert backend.received == []


def test_guard_checks_the_text_even_if_the_masker_fails(gateway, backend, monkeypatch):
    gateway.mask_document("d", "Nadia Voss signed.")
    # Pretend a bug makes the masker return the raw section.
    monkeypatch.setattr(gateway, "_mask", lambda *a: ("Voss left.", gateway._load("d")))
    for call in (lambda: gateway.complete("d", "", "x"), lambda: gateway.embed("d", "x")):
        with pytest.raises(LeakBlocked, match="^Call blocked: PERSON in text$"):
            call()
    assert backend.received == []


def test_guard_allows_ordinary_words(gateway, backend):
    gateway.complete("d", "Check the price. Limit: $620,000.", "Helen Price paid $620.")
    assert len(backend.received) == 1


# --- Only one file may talk to Google ---


def test_only_the_gemini_backend_imports_google_genai():
    importers = set()
    for path in [*(ROOT / "app").rglob("*.py"), *(ROOT / "tests").rglob("*.py")]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [f"{node.module}.{alias.name}" for alias in node.names]
            else:
                continue
            if any(m.startswith("google.genai") for m in modules):
                importers.add(path.relative_to(ROOT).as_posix())
    assert importers == {"app/llm/gemini_backend.py"}
