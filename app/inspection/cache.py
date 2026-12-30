"""Keep valid AI replies, so the same section is not paid for twice.

This is a separate file from the PII mappings. It holds masked text only, and can be
deleted at any time. A broken cache must never stop an inspection: it is just a miss.
"""

import hashlib
import json
import logging
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, NamedTuple

from app.masking.store import make_private_file

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "var" / "inspection_cache.db"

logger = logging.getLogger(__name__)


class CacheKey(NamedTuple):
    document: str
    prompt_version: str
    model_id: str
    section: str


def fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def make_key(
    document_id: str, instructions: str, schema: dict[str, Any], model_id: str, section_text: str
) -> CacheKey:
    """instructions include the rules, so changing a rule changes the prompt version."""
    prompt = json.dumps([instructions, schema], sort_keys=True)
    return CacheKey(
        # Hashed, because a file name can contain a client's name.
        document=fingerprint(document_id),
        prompt_version=fingerprint(prompt),
        model_id=model_id,
        section=fingerprint(section_text),
    )


class InspectionCache:
    def __init__(self, path: Path = DEFAULT_PATH):
        self.path = Path(path)

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        # Set up every time, so deleting the file while the app runs is harmless.
        make_private_file(self.path)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS replies (document TEXT, prompt_version TEXT,"
                " model_id TEXT, section TEXT, reply TEXT NOT NULL,"
                " PRIMARY KEY (document, prompt_version, model_id, section))"
            )
            yield db

    def load(self, key: CacheKey) -> str | None:
        try:
            with self._open() as db:
                row = db.execute(
                    "SELECT reply FROM replies WHERE document = ? AND prompt_version = ?"
                    " AND model_id = ? AND section = ?",
                    key,
                ).fetchone()
        except (sqlite3.Error, OSError) as error:
            logger.warning("Inspection cache not read: %s", type(error).__name__)
            return None
        return row[0] if row else None

    def save(self, key: CacheKey, reply: str) -> None:
        try:
            with self._open() as db:
                db.execute("INSERT OR REPLACE INTO replies VALUES (?, ?, ?, ?, ?)", (*key, reply))
        except (sqlite3.Error, OSError, ValueError) as error:  # ValueError: broken characters
            logger.warning("Inspection cache not saved: %s", type(error).__name__)
