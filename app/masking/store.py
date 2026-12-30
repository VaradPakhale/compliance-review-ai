"""Save each document's masking result by document_id in SQLite.

The database holds raw PII and is NOT encrypted. Only file permissions protect it.
Error messages leave out the document_id too, because a file name can contain a name.
"""

import json
import os
import sqlite3
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

from app.masking.masker import MaskedSpan, MaskResult, SavedValue

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "var" / "masking.db"


def make_private_file(path: Path) -> None:
    """Create the file as owner-only before SQLite opens it.

    That way there is no moment when others can read it. chmod also covers an older file.
    """
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
    os.chmod(path, 0o600)


class MappingNotFound(Exception):
    """No mapping is saved for this document."""


class MappingStore:
    def __init__(self, path: Path = DEFAULT_PATH):
        self.path = Path(path)
        make_private_file(self.path)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS documents"
                " (document_id TEXT PRIMARY KEY, result TEXT NOT NULL)"
            )

    def save(self, document_id: str, result: MaskResult) -> None:
        """Save one document's result as JSON, replacing any earlier version."""
        # "with db" commits on success and rolls back on error.
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "INSERT OR REPLACE INTO documents VALUES (?, ?)",
                (document_id, json.dumps(asdict(result))),
            )

    def load(self, document_id: str) -> MaskResult:
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                "SELECT result FROM documents WHERE document_id = ?", (document_id,)
            ).fetchone()
        if row is None:
            raise MappingNotFound("No mapping is saved for this document.")
        data = json.loads(row[0])
        data["spans"] = [MaskedSpan(**span) for span in data["spans"]]
        data["values"] = [SavedValue(**value) for value in data["values"]]
        return MaskResult(**data)
