"""Dev only: show a document beside the exact payload the AI would receive.

    APP_ENV=dev python -m app.dev.payload_viewer <file>

It uses the real gateway with the fake backend, so nothing is sent. It prints raw PII
on your screen, so it refuses to run unless APP_ENV=dev.
"""

import json
import os
import sys
import tempfile
from collections import Counter
from dataclasses import asdict
from itertools import zip_longest
from pathlib import Path
from textwrap import wrap

from app.llm.client import MaskedLLMClient
from app.llm.fake_backend import FakeBackend
from app.masking.store import MappingStore

SAMPLE_INSTRUCTIONS = "Summarise this document in two sentences. Copy tokens such as [CLIENT_1] exactly."
WIDTH = 60


def side_by_side(left: str, right: str) -> str:
    rows = [f"{'ORIGINAL (raw PII)':<{WIDTH}} | SENT TO THE AI", "-" * WIDTH + "-+-" + "-" * WIDTH]
    for a, b in zip_longest(left.splitlines(), right.splitlines(), fillvalue=""):
        for x, y in zip_longest(wrap(a, WIDTH) or [""], wrap(b, WIDTH) or [""], fillvalue=""):
            rows.append(f"{x:<{WIDTH}} | {y}".rstrip())
    return "\n".join(rows)


def show(text: str) -> str:
    backend = FakeBackend()
    # A temporary database, so looking at a file leaves no PII behind.
    with tempfile.TemporaryDirectory() as folder:
        store = MappingStore(Path(folder) / "viewer.db")
        MaskedLLMClient(backend, store).complete("viewer", SAMPLE_INSTRUCTIONS, text)
        saved = store.load("viewer")
    payload = backend.received[0]

    uses = Counter(span.token for span in saved.spans)
    lines = [side_by_side(text, payload.text), "", "TOKENS"]
    for kind in sorted({token.strip("[]").rsplit("_", 1)[0] for token in uses}):
        counts = [n for token, n in uses.items() if token.startswith(f"[{kind}_")]
        lines.append(f"  {kind:<8} {len(counts)} different, used {sum(counts)} times")
    lines += ["", "EXACT PAYLOAD (as JSON)", json.dumps(asdict(payload), indent=2, ensure_ascii=False)]
    return "\n".join(lines)


def main() -> None:
    if os.environ.get("APP_ENV") != "dev":
        sys.exit("Refusing to run: this prints raw PII. Set APP_ENV=dev to use it.")
    if len(sys.argv) != 2:
        sys.exit("Usage: APP_ENV=dev python -m app.dev.payload_viewer <file>")
    print(show(Path(sys.argv[1]).read_text(encoding="utf-8")))


if __name__ == "__main__":
    main()
