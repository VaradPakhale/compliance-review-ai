"""Find the past documents that are most like this one, only for the officer to read.

This code gets document ids and types. It never gets a note, an officer or a file name, so
it cannot send one to the AI. The code that finds violations and missing disclosures must
never import it, and a test checks that.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from math import ceil, sqrt, sumprod
from typing import NamedTuple

from pydantic import TypeAdapter, ValidationError

from app.absence.disclosures import Disclosure, required_for
from app.absence.engine import TASK
from app.absence.passages import distance, split_passages
from app.inspection.agent import problem_code
from app.inspection.cache import CacheKey, InspectionCache, make_key
from app.llm.client import MAX_EMBED_TEXTS, LLMError, MaskedLLMClient
from app.llm.retry import is_temporary
from app.masking.store import MappingStore

MOST = 3  # matches shown to the officer
MAX_NEW = 5  # past documents embedded in one lookup, so opening the panel stays quick
# Measured on 21 invented documents with gemini-embedding-2: two documents of different types
# scored up to 0.969, so a lower score proves little. Measure again for another model.
WEAK_BELOW = 0.97


class Document(NamedTuple):
    document_id: str
    document_type: str | None


@dataclass(frozen=True)
class Match:
    document_id: str
    similarity: float  # 1 means the same direction

    @property
    def weak(self) -> bool:
        return self.similarity < WEAK_BELOW


@dataclass(frozen=True)
class Matches:
    closest: list[Match]  # the best one first
    not_compared: int = 0  # past documents without an embedding so far


def average(vectors: list[list[float]]) -> list[float]:
    """One vector for a whole document. Each sentence counts the same."""
    units = []
    for vector in vectors:
        length = sqrt(sumprod(vector, vector))
        units.append([x / length for x in vector])
    return [sum(column) / len(units) for column in zip(*units, strict=True)]


class PrecedentLookup:
    def __init__(
        self,
        client: MaskedLLMClient,
        store: MappingStore,
        disclosures: list[Disclosure],
        sentences: InspectionCache,
        averages: InspectionCache,
    ):
        """sentences is the cache of the disclosure check, and is only read here."""
        self._client = client
        self._store = store
        self._disclosures = disclosures
        self._sentences = sentences
        self._averages = averages

    def find(self, current: Document, decided: Sequence[Document]) -> Matches:
        """Compare with documents that have a decision. On a tie, the first one given wins.

        Raises an error if the current document has no embedding and cannot get one.
        """
        decided = [d for d in decided if d.document_id != current.document_id]
        if not decided:
            return Matches([])  # nothing to compare with, so no AI call either
        mine = self._saved(current) or self._ask(current)
        matches, not_compared, calls_left = [], 0, MAX_NEW
        for past in decided:
            # One past document that fails must not hide the others.
            try:
                theirs = self._saved(past)
                if theirs is None and calls_left:
                    calls_left -= 1
                    theirs = self._ask(past)
                if theirs is not None:
                    similarity = round(1 - distance(mine, theirs), 3)
                    matches.append(Match(past.document_id, similarity))
                    continue
            except Exception as error:
                problem_code(error)  # logs a bug in our own code, without any text
                if isinstance(error, LLMError) and is_temporary(error):
                    calls_left = 0  # the AI is busy or down, so do not keep asking
            not_compared += 1
        matches.sort(key=lambda match: -match.similarity)
        return Matches(matches[:MOST], not_compared)

    def _key(self, document: Document) -> CacheKey:
        # The text of a document never changes, so its id is enough.
        return make_key(document.document_id, TASK, {}, self._client.embed_model_id, "average")

    def _saved(self, document: Document) -> list[float] | None:
        """Return the document's vector without calling the AI, or None."""
        if (saved := self._averages.load(self._key(document))) is not None:
            try:
                return TypeAdapter(list[float]).validate_json(saved) or None
            except ValidationError:
                pass  # damaged entry: work it out again
        vectors = self._from_disclosure_check(document)
        return self._keep(document, vectors) if vectors else None

    def _from_disclosure_check(self, document: Document) -> list[list[float]] | None:
        """Return the sentence embeddings that the disclosure check has already paid for."""
        if document.document_type is None:
            return None
        required = required_for(document.document_type, self._disclosures)
        passages = self._passages(document)
        examples = [e for d in required for e in d.examples]
        # The same key as in AbsenceEngine. If they ever differ, we only pay for a call.
        key = make_key(
            document.document_id,
            TASK,
            {"examples": examples},
            self._client.embed_model_id,
            json.dumps(passages),
        )
        if (saved := self._sentences.load(key)) is None:
            return None
        try:
            vectors = TypeAdapter(list[list[float]]).validate_json(saved)
        except ValidationError:
            return None
        # The embeddings of the examples come last. They are not part of the document.
        complete = len(vectors) == len(passages) + len(examples) and all(vectors)
        return vectors[: len(passages)] if complete else None

    def _ask(self, document: Document) -> list[float]:
        """Embed the masked sentences with one request, and keep the result."""
        passages = self._passages(document)
        # From a long document, take sentences spread evenly over all of it.
        step = ceil(len(passages) / MAX_EMBED_TEXTS)
        vectors = self._client.embed(document.document_id, passages[::step], task=TASK)
        return self._keep(document, vectors)

    def _passages(self, document: Document) -> list[str]:
        masked = self._store.load(document.document_id).masked_text
        return [p.text for p in split_passages(masked)]

    def _keep(self, document: Document, vectors: list[list[float]]) -> list[float]:
        vector = average(vectors)
        self._averages.save(self._key(document), json.dumps(vector))
        return vector
