"""Load the test documents, their answer keys and the notes about them."""

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[2] / "data"

NEW = "New documents"
ORIGINAL = "Original samples"
FOLDERS = {NEW: DATA / "eval", ORIGINAL: DATA}


@dataclass(frozen=True)
class Document:
    name: str  # can contain a client's name, so it is never printed as it is
    group: str
    text: str = field(repr=False)
    answer: dict[str, Any] = field(repr=False)


def load_documents() -> list[Document]:
    documents = []
    for group, folder in FOLDERS.items():
        answers = json.loads((folder / "expected.json").read_text(encoding="utf-8"))
        for path in sorted((folder / "documents").iterdir()):
            text = path.read_text(encoding="utf-8")
            documents.append(Document(path.name, group, text, answers[path.name]))
    return documents


def load_notes() -> dict[str, Any]:
    return json.loads((DATA / "eval" / "notes.json").read_text(encoding="utf-8"))


def key_fingerprint(documents: list[Document]) -> str:
    """Changes if any label or any document changes, so the report shows which key was used."""
    content = [[d.name, d.group, d.text, d.answer] for d in documents]
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()[:12]
