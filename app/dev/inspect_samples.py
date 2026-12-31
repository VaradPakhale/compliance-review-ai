"""Dev only: inspect every sample document with the real AI and compare with the answer key.

    python -m app.dev.inspect_samples

This uses your API key and quota: about 20 calls, or more if some are retried. There is
no cache, so every call is real. It prints masked text only, but it does print the sample
file names.
"""

import json
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from app.absence.disclosures import load_disclosures
from app.absence.engine import AbsenceEngine
from app.absence.result import MESSAGES, DisclosureResult
from app.inspection.agent import InspectionAgent
from app.inspection.result import RATE_LIMITED, InspectionResult
from app.inspection.rules import AllRules, load_rules
from app.inspection.validator import Flag, cover_whole, shift
from app.llm.client import Backend, EmbedPayload, LLMError, MaskedLLMClient, Payload
from app.llm.gemini_backend import GeminiBackend
from app.llm.retry import RetryingBackend
from app.masking.masker import MaskResult
from app.masking.store import MappingStore

DATA = Path(__file__).resolve().parents[2] / "data"
PAUSE_SECONDS = 7  # free limits differ per model, so check yours


class PacedBackend:
    """Wait between calls, and show why a call failed."""

    def __init__(self, backend: Backend, pause: float, sleep: Callable[[float], None]):
        self._backend = backend
        self._pause = pause
        self._sleep = sleep
        self._called = False
        self.model_id = backend.model_id
        self.embed_model_id = backend.embed_model_id

    def complete(self, payload: Payload) -> str:
        return self._run(lambda: self._backend.complete(payload))

    def embed(self, payload: EmbedPayload) -> list[list[float]]:
        return self._run(lambda: self._backend.embed(payload))

    def _run(self, call: Callable[[], Any]) -> Any:
        if self._called:
            self._sleep(self._pause)
        self._called = True
        try:
            return call()
        except LLMError as error:
            print(f"  {error}")  # safe: these messages never contain document text
            raise


@dataclass(frozen=True)
class Expected:
    """One violation from the answer key, in masked text."""

    rule_id: str
    start: int
    end: int
    passage: str


def mask_expected(violations: list[dict[str, str]], text: str, saved: MaskResult) -> list[Expected]:
    """Find each passage in the original, then move its position to the masked text.

    Masking the passage alone could number its tokens differently from the document.
    """
    expected = []
    for item in violations:
        start = text.find(item["passage"])
        if start == -1:
            raise ValueError(f"A {item['rule_id']} passage in expected.json is not in its document.")
        start, end = cover_whole(
            start, start + len(item["passage"]), [(s.start, s.end) for s in saved.spans]
        )
        ends = [(s.end, s.masked_end) for s in saved.spans]
        start, end = shift(start, ends), shift(end, ends)
        expected.append(Expected(item["rule_id"], start, end, saved.masked_text[start:end]))
    return expected


def matches(expected: Expected, flag: Flag) -> bool:
    """Same rule and overlapping positions."""
    return flag.rule_id == expected.rule_id and any(
        p.masked_start < expected.end and p.masked_end > expected.start for p in flag.positions
    )


def compare(expected: list[Expected], result: InspectionResult) -> list[tuple[str, str, str]]:
    """Return (outcome, rule_id, masked passage) rows."""
    rows = []
    for item in expected:
        failed = any(
            s.status != "checked" and s.start < item.end and s.end > item.start
            for s in result.sections
        )
        if any(matches(item, flag) for flag in result.flags):
            outcome = "FOUND"
        else:
            # The AI cannot miss what it never answered about.
            outcome = "NOT CHECKED" if failed else "MISSED"
        rows.append((outcome, item.rule_id, item.passage))
    for flag in result.flags:
        if not any(matches(item, flag) for item in expected):
            rows.append(("EXTRA", flag.rule_id, flag.passage))
    return rows


def compare_disclosures(
    expected: list[str], result: DisclosureResult
) -> list[tuple[str, str, str]]:
    """Return (outcome, disclosure_id, masked text) rows for every required disclosure."""
    if not result.checked:
        return [("UNCHECKED", d.disclosure_id, d.title) for d in result.required]
    rows = []
    for m in result.missing:
        outcome = "MISSING OK" if m.disclosure_id in expected else "MISSING WRONG"
        unproven = "quote failed, " if m.quote_failed else ""
        note = f"({unproven}distance {m.distance:.2f}) closest: {m.closest_text}"
        rows.append((outcome, m.disclosure_id, note))
    for f in result.found:
        outcome = "PRESENT WRONG" if f.disclosure_id in expected else "PRESENT OK"
        rows.append((outcome, f.disclosure_id, f.passage))
    return sorted(rows, key=lambda row: row[1])


def run(backend: Backend, pause: float = PAUSE_SECONDS, sleep: Callable = time.sleep) -> bool:
    """Print the comparison. Return False if a 429 stopped the run early."""
    answers = json.loads((DATA / "expected.json").read_text(encoding="utf-8"))
    paths = sorted((DATA / "documents").iterdir())
    totals: Counter[str] = Counter()
    finished = 0
    # A temporary database, so the run leaves no mapping behind.
    with tempfile.TemporaryDirectory() as folder:
        store = MappingStore(Path(folder) / "samples.db")
        paced = PacedBackend(backend, pause, sleep)
        client = MaskedLLMClient(RetryingBackend(paced, sleep), store)
        agent = InspectionAgent(client, store, AllRules(load_rules()))
        absence = AbsenceEngine(client, store, load_disclosures())
        for path in paths:
            print(f"\n{path.name}")
            text = path.read_text(encoding="utf-8")
            result = agent.inspect(path.name, text)
            limited = any(section.problem == RATE_LIMITED for section in result.sections)
            answer = answers[path.name]
            disclosures = absence.check(path.name, answer["document_type"], limited=limited)
            if limited or disclosures.problem == RATE_LIMITED:
                print("  Stopped by a rate limit (429). This document is not counted.")
                break
            finished += 1
            expected = mask_expected(answer["violations"], text, store.load(path.name))
            for outcome, rule_id, passage in compare(expected, result):
                totals[outcome] += 1
                print(f"  {outcome:<11} {rule_id:<10} {passage}")
            for notice in result.notices:
                print(f"  {notice}")
            for section in result.sections:
                if section.problem:
                    totals["FAILED SECTIONS"] += 1
                for code, count in section.discarded.items():
                    totals["DISCARDED"] += count
                    print(f"  DISCARDED   {count} x {code}")
            if not expected and not result.flags and result.complete:
                print("  No flags, as expected.")
            for outcome, disclosure_id, note in compare_disclosures(
                answer["missing_disclosures"], disclosures
            ):
                totals[outcome] += 1
                print(f"  {outcome:<13} {disclosure_id} {note}")
            if disclosures.problem:
                print(f"  Disclosures were not checked. {MESSAGES[disclosures.problem]}")

    print(f"\nTOTAL for {finished} of {len(paths)} documents")
    for name in ("FOUND", "MISSED", "EXTRA", "DISCARDED", "NOT CHECKED", "FAILED SECTIONS"):
        print(f"  {name:<15} {totals[name]}")
    # WRONG means the answer key says the opposite.
    print("REQUIRED DISCLOSURES")
    for name in ("MISSING OK", "PRESENT OK", "MISSING WRONG", "PRESENT WRONG", "UNCHECKED"):
        print(f"  {name:<15} {totals[name]}")
    return finished == len(paths)


def main() -> None:
    load_dotenv()
    try:
        backend = GeminiBackend()
    except LLMError as error:
        sys.exit(str(error))
    if not run(backend):
        sys.exit("Rate limited. Wait and run it again.")


if __name__ == "__main__":
    main()
