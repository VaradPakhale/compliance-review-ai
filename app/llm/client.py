"""The only way document text reaches an AI model.

MaskedLLMClient masks the text itself, checks the whole payload for leaks, and only
then hands it to a backend. Callers pass raw text and cannot switch masking off.
"""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field, fields, replace
from threading import Lock
from typing import Any, Protocol

from app.masking.cleaning import clean
from app.masking.detector import clean_known_names, find_value
from app.masking.masker import MaskResult, mask_text, restore_text
from app.masking.store import MappingNotFound, MappingStore

# Texts per embedding request. Google's docs give no limit, so this is a careful choice.
MAX_EMBED_TEXTS = 100


class LLMError(Exception):
    """The AI call failed. The message never contains document text."""

    def __init__(
        self,
        message: str,
        status: int | None = None,
        no_answer: bool = False,
        retry_after: float | None = None,
    ):
        super().__init__(message)
        self.status = status  # HTTP status, if there was one. 429 means "slow down".
        self.no_answer = no_answer  # a timeout or a broken connection
        self.retry_after = retry_after  # seconds the server asked us to wait


class AINotSetUp(LLMError):
    """A setting is missing, such as the API key."""


class LeakBlocked(Exception):
    """The final guard found a raw value, so nothing was sent."""


class DocumentAlreadyMasked(Exception):
    """This document_id already has a saved masking that does not fit the request."""


@dataclass(frozen=True)
class Payload:
    """Everything a backend may send. There is no document_id, as it can hold a name."""

    text: str = field(repr=False)
    instructions: str = field(default="", repr=False)
    response_schema: dict[str, Any] | None = field(default=None, repr=False)


@dataclass(frozen=True)
class EmbedPayload:
    """Texts that each get their own embedding. The task is put in front of every text."""

    texts: tuple[str, ...] = field(repr=False)
    task: str = ""


class Backend(Protocol):
    model_id: str
    embed_model_id: str

    def complete(self, payload: Payload) -> str: ...

    def embed(self, payload: EmbedPayload) -> list[list[float]]: ...


def all_strings(value: Any) -> Iterator[str]:
    """Yield every string inside nested dicts and lists, including the keys."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from all_strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from all_strings(item)
    elif value is not None:
        yield str(value)


def check_for_leaks(payload: Payload | EmbedPayload, saved: MaskResult) -> None:
    """Raise LeakBlocked if any raw value of this document is in the payload.

    It reads every field there is, so a new field can never be forgotten here. It cleans
    the text exactly like the masker, so a hidden character cannot get a value past it.
    """
    # Values saved by an older version of this app were not cleaned yet.
    raw_values = {(v.type, clean(v.value).text) for v in saved.values}
    raw_values |= {("PERSON", clean(name).text) for name in saved.known_names}
    for place in (f.name for f in fields(payload)):
        for string in all_strings(getattr(payload, place)):
            string = clean(string).text
            for kind, value in raw_values:
                if find_value(string, kind, value):
                    # Say what and where, but never the value.
                    raise LeakBlocked(f"Call blocked: {kind} in {place}")


def same_names(given: list[str], saved: list[str]) -> bool:
    """Compare name lists, ignoring order, case, titles and extra spaces."""

    def keys(names: list[str]) -> set[str]:
        return {name.lower() for name in clean_known_names(names)}

    return keys(given) == keys(saved)


class MaskedLLMClient:
    def __init__(self, backend: Backend, store: MappingStore):
        self._backend = backend
        self._store = store
        # Two sections masked at once could give one token to two different values.
        self._lock = Lock()

    @property
    def model_id(self) -> str:
        return self._backend.model_id

    @property
    def embed_model_id(self) -> str:
        return self._backend.embed_model_id

    def mask_document(self, document_id: str, text: str, known_names: Iterable[str] = ()) -> str:
        """Mask and save a whole document. Call this before sending it in sections.

        Calling it again is fine with the same text, and either no names or the same ones.
        """
        known_names = list(known_names)
        with self._lock:
            saved = self._load(document_id)
            if saved is None:
                return self._mask_first(document_id, text, known_names).masked_text
            new_names = known_names and not same_names(known_names, saved.known_names)
            if new_names or restore_text(saved.masked_text, saved.spans) != text:
                raise DocumentAlreadyMasked(
                    "This document is already masked. Use a new document_id for new text or names."
                )
            return saved.masked_text

    def complete(
        self,
        document_id: str,
        instructions: str,
        text: str | list[str],
        response_schema: Any = None,
        known_names: Iterable[str] = (),
    ) -> str:
        """Send text with instructions and return the AI reply, still masked.

        text can also be a list of passages from a document that is already masked.
        response_schema is a JSON schema dict or a Pydantic model class.
        """
        if hasattr(response_schema, "model_json_schema"):
            response_schema = response_schema.model_json_schema()
        if isinstance(text, str):
            masked, saved = self._mask(document_id, text, known_names)
        else:
            # Joined only after masking: masking the joined text could change the passages.
            passages, saved = self._mask_all(document_id, text)
            masked = "\n\n".join(passages)
        payload = Payload(masked, instructions, response_schema)
        check_for_leaks(payload, saved)
        return self._backend.complete(payload)

    def embed(
        self, document_id: str, passages: list[str], our_texts: Iterable[str] = (), task: str = ""
    ) -> list[list[float]]:
        """Return one embedding for each passage, then one for each of our_texts.

        our_texts are written by us, like instructions. They are not masked, but the
        leak check still reads them.
        """
        masked, saved = self._mask_all(document_id, passages)
        texts = (*masked, *our_texts)
        payloads = [
            EmbedPayload(texts[i : i + MAX_EMBED_TEXTS], task)
            for i in range(0, len(texts), MAX_EMBED_TEXTS)
        ]
        for payload in payloads:  # check everything before sending anything
            check_for_leaks(payload, saved)
        embeddings: list[list[float]] = []
        for payload in payloads:
            answer = self._backend.embed(payload)
            # With one missing, every later text would get the embedding of another text.
            if len(answer) != len(payload.texts) or not all(answer):
                raise LLMError("The number of embeddings does not match the number of texts.")
            embeddings += answer
        return embeddings

    def _load(self, document_id: str) -> MaskResult | None:
        try:
            return self._store.load(document_id)
        except MappingNotFound:
            return None

    def _mask_first(self, document_id: str, text: str, known_names: list[str]) -> MaskResult:
        if not text.strip():
            raise ValueError("The document has no text.")
        result = mask_text(text, known_names)
        self._store.save(document_id, result)
        return result

    def _mask_all(self, document_id: str, texts: list[str]) -> tuple[list[str], MaskResult]:
        """Mask each text on its own. The last result knows every value found so far."""
        if not texts:
            raise ValueError("There is no text to send.")
        results = [self._mask(document_id, text, ()) for text in texts]
        return [masked for masked, _ in results], results[-1][1]

    def _mask(
        self, document_id: str, text: str, known_names: Iterable[str]
    ) -> tuple[str, MaskResult]:
        """Return (text to send, everything saved for the document)."""
        known_names = list(known_names)
        with self._lock:
            saved = self._load(document_id)
            if saved is None:
                saved = self._mask_first(document_id, text, known_names)
                return saved.masked_text, saved
            if known_names:
                raise DocumentAlreadyMasked(
                    "known_names can only be given when a document is first masked."
                )
            # A slice of our own masked text is sent as it is. AI quotes are checked
            # against that saved text, so every character must stay the same.
            if text in saved.masked_text:
                return text, saved

            section = mask_text(text, earlier=saved)
            # Keep the whole document's text and spans. Add only the new values.
            saved = replace(
                saved,
                mapping=section.mapping,
                values=section.values,
                reserved=section.reserved,
            )
            self._store.save(document_id, saved)
            return section.masked_text, saved
