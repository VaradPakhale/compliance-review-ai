"""Save token mappings and spans by document_id in SQLite.

The database holds raw PII and is NOT encrypted. Only file permissions protect it.
Error messages leave out the document_id too, because a file name can contain a name.
"""

import json
import os
import sqlite3
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

from app.masking.masker import MaskedSpan, MaskResult

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "var" / "masking.db"


class MappingNotFound(Exception):
    """No mapping is saved for this document."""


class MappingStore:
    def __init__(self, path: Path = DEFAULT_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Create the file as owner-only before SQLite opens it, so there is no
        # moment when others can read it. chmod also covers an older file.
        os.close(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600))
        os.chmod(self.path, 0o600)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS maskings"
                " (document_id TEXT PRIMARY KEY, mapping TEXT NOT NULL, spans TEXT NOT NULL)"
            )

    def save(self, document_id: str, result: MaskResult) -> None:
        """Save one document's mapping and spans, replacing any earlier version."""
        row = (
            document_id,
            json.dumps(result.mapping),
            json.dumps([asdict(span) for span in result.spans]),
        )
        # "with db" commits on success and rolls back on error.
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT OR REPLACE INTO maskings VALUES (?, ?, ?)", row)

    def load(self, document_id: str) -> tuple[dict[str, str], list[MaskedSpan]]:
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                "SELECT mapping, spans FROM maskings WHERE document_id = ?", (document_id,)
            ).fetchone()
        if row is None:
            raise MappingNotFound("No mapping is saved for this document.")
        return json.loads(row[0]), [MaskedSpan(**span) for span in json.loads(row[1])]
