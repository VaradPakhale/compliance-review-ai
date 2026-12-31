"""Run the evaluation. Every valid AI answer is saved at once, so a run can be continued."""

import json
import re
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from app.absence.disclosures import load_disclosures, required_for
from app.absence.engine import TASK, AbsenceEngine, AIAnswers
from app.absence.engine import build_instructions as disclosure_instructions
from app.dev.inspect_samples import PAUSE_SECONDS, PacedBackend
from app.eval.documents import Document, key_fingerprint, load_documents, load_notes
from app.eval.report import Run, build_report, build_tables
from app.eval.score import Score, score_document
from app.inspection.agent import ASK_AGAIN, AIReply, InspectionAgent
from app.inspection.agent import build_instructions as rule_instructions
from app.inspection.cache import InspectionCache, fingerprint
from app.inspection.result import RATE_LIMITED
from app.inspection.rules import AllRules, load_rules
from app.llm.client import AINotSetUp, Backend, EmbedPayload, MaskedLLMClient, Payload
from app.llm.retry import RetryingBackend
from app.masking.masker import MaskResult
from app.masking.store import MappingStore

ROOT = Path(__file__).resolve().parents[2]
# Not the app's cache. The key of each answer holds the model, the prompt with its rules and
# the masked text, so an answer to anything that has changed is never used.
PROGRESS = ROOT / "var" / "eval_cache.db"
REPORT = ROOT / "EVALUATION.md"


class CountingBackend:
    """Sends nothing. It counts the calls that a run would need."""

    def __init__(self, backend: Backend):
        self.model_id = backend.model_id
        self.embed_model_id = backend.embed_model_id
        self.calls = 0

    def complete(self, payload: Payload) -> str:
        self.calls += 1
        raise AINotSetUp("Only counting.")

    def embed(self, payload: EmbedPayload) -> list[list[float]]:
        self.calls += 2  # this one, and the question that follows it
        raise AINotSetUp("Only counting.")


@dataclass
class Checker:
    """Both checks, with one store and one cache."""

    backend: Backend
    store: MappingStore
    cache: InspectionCache | None

    def __post_init__(self) -> None:
        client = MaskedLLMClient(self.backend, self.store)
        self.agent = InspectionAgent(client, self.store, AllRules(load_rules()), self.cache)
        self.absence = AbsenceEngine(client, self.store, load_disclosures(), self.cache)

    def check(self, document: Document) -> tuple[Score, bool]:
        """Return (score, True if the usage limit was reached)."""
        kind = document.answer["document_type"]
        result = self.agent.inspect(document.name, document.text)
        limited = any(s.problem == RATE_LIMITED for s in result.sections)
        disclosures = self.absence.check(document.name, kind, limited=limited)
        limited = limited or disclosures.problem == RATE_LIMITED
        saved = self.store.load(document.name)
        score = score_document(
            document,
            safe_label(document.name, saved),
            result,
            disclosures,
            required_for(kind, load_disclosures()),
            saved,
        )
        return score, limited


def safe_label(name: str, saved: MaskResult) -> str:
    """Hide client names in a file name: "agreement_[CLIENT_1].txt"."""
    for token, value in saved.mapping.items():
        words = re.findall(r"\w+", value.lower())
        if token.startswith("[CLIENT_") and words:
            name = name.replace("_".join(words), token)
    return name


def prompt_version() -> str:
    """Changes if a prompt, a rule, a disclosure or an answer format changes."""
    parts = [
        rule_instructions(load_rules()),
        AIReply.model_json_schema(),
        disclosure_instructions(load_disclosures()),
        AIAnswers.model_json_schema(),
        TASK,
        ASK_AGAIN,
    ]
    return fingerprint(json.dumps(parts, sort_keys=True))[:12]


def count_calls(
    documents: list[Document], backend: Backend, store: MappingStore, cache: InspectionCache | None
) -> int:
    """Without a cache, this is the number of calls for a run from the start."""
    counter = CountingBackend(backend)
    checker = Checker(counter, store, cache)
    for document in documents:
        checker.check(document)
    return counter.calls


def refuse_raw_pii(text: str, documents: list[Document]) -> None:
    """The last check before anything is printed or written."""
    for document in documents:
        for item in document.answer["pii"]:
            if re.sub(r"^(Mr|Mrs|Ms|Dr)\. ", "", item["text"]) in text:
                raise RuntimeError(f"Report not written: it would show a raw {item['type']}.")


def run(
    backend: Backend,
    fresh: bool = False,
    pause: float = PAUSE_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    progress: Path = PROGRESS,
    report: Path = REPORT,
) -> bool:
    """Print the tables and write the report. Return False if anything was not checked."""
    documents = load_documents()
    if fresh:
        progress.unlink(missing_ok=True)
    cache = InspectionCache(progress)
    scores: list[Score] = []
    # A temporary database, so the run leaves no client details behind.
    with tempfile.TemporaryDirectory() as folder:
        store = MappingStore(Path(folder) / "masking.db")
        all_calls = count_calls(documents, backend, store, None)
        calls = count_calls(documents, backend, store, cache)
        print(f"{len(documents)} documents. This run needs {calls} AI calls, plus any retries.")
        if calls < all_calls:
            print(f"The other {all_calls - calls} answers were saved by an earlier run.")
        paced = PacedBackend(backend, pause, sleep)
        checker = Checker(RetryingBackend(paced, sleep), store, cache)
        for number, document in enumerate(documents, start=1):
            score, limited = checker.check(document)
            if limited:
                print("Stopped: the AI service's usage limit was reached (429).")
                break
            scores.append(score)
            note = "" if score.fully_checked else " (NOT fully checked)"
            print(f"  {number}/{len(documents)} {score.label}{note}")

    done = Run(
        date=date.today().isoformat(),
        model_id=backend.model_id,
        embed_model_id=backend.embed_model_id,
        prompt_version=prompt_version(),
        key_version=key_fingerprint(documents),
        documents=len(documents),
        calls=calls,
        all_calls=all_calls,
        scores=scores,
        notes=load_notes(),
    )
    text = build_report(done)
    refuse_raw_pii(text, documents)
    print("\n" + build_tables(done))
    report.write_text(text, encoding="utf-8")
    print(f"Report written to {report.name}.")
    if not done.complete:
        print("INCOMPLETE. Run it again without --fresh to continue: saved answers are kept.")
    return done.complete
