"""Save file names, analyses and decisions in SQLite.

The document text is not here: it is rebuilt from the saved masking. Analyses are saved
masked. File names, officer names and notes can hold client names, so the file is
owner-only, like the masking database.
"""

import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from app.absence.result import NO_DOCUMENT_TYPE, DisclosureResult
from app.inspection.result import InspectionResult
from app.inspection.rules import Rule
from app.masking.store import make_private_file

PENDING = "pending review"


class Analysis(BaseModel):
    """The masked result, and the flagged rules as they were worded at that time."""

    result: InspectionResult
    rules: list[Rule]
    # An analysis saved before this field existed did not check any disclosures.
    disclosures: DisclosureResult = DisclosureResult(problem=NO_DOCUMENT_TYPE)

    @property
    def complete(self) -> bool:
        return self.result.complete and self.disclosures.checked


@dataclass(frozen=True)
class Record:
    document_id: str
    filename: str = field(repr=False)
    uploaded_at: str
    document_type: str | None  # None if it was added before document types existed
    analysis: Analysis | None = field(repr=False)
    analysed_at: str | None
    decision: str | None  # "approved" or "rejected"
    officer: str | None = field(repr=False)
    note: str | None = field(repr=False)
    analysis_was_complete: bool | None  # at the time of the decision
    decided_at: str | None

    @property
    def status(self) -> str:
        return self.decision or PENDING


def now() -> str:
    return datetime.now(UTC).isoformat()


def to_record(row: sqlite3.Row) -> Record:
    values = dict(row)
    if values["analysis"] is not None:
        values["analysis"] = Analysis.model_validate_json(values["analysis"])
    if values["analysis_was_complete"] is not None:
        values["analysis_was_complete"] = bool(values["analysis_was_complete"])
    return Record(**values)


class ReviewStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        make_private_file(self.path)
        self._run(
            "CREATE TABLE IF NOT EXISTS documents ("
            " document_id TEXT PRIMARY KEY, filename TEXT NOT NULL, uploaded_at TEXT NOT NULL,"
            " analysis TEXT, analysed_at TEXT,"
            " decision TEXT CHECK (decision IN ('approved', 'rejected')),"
            " officer TEXT, note TEXT, analysis_was_complete INTEGER, decided_at TEXT,"
            " document_type TEXT)"
        )
        # A file made before document types existed. Its documents get no type.
        columns, _ = self._run("PRAGMA table_info(documents)")
        if "document_type" not in {column["name"] for column in columns}:
            self._run("ALTER TABLE documents ADD COLUMN document_type TEXT")

    def _run(self, sql: str, values: tuple = ()) -> tuple[list[sqlite3.Row], int]:
        """Return (rows, number of changed rows)."""
        with closing(sqlite3.connect(self.path)) as db, db:
            db.row_factory = sqlite3.Row
            cursor = db.execute(sql, values)
            return cursor.fetchall(), cursor.rowcount

    def add(self, document_id: str, filename: str, document_type: str) -> None:
        self._run(
            "INSERT INTO documents (document_id, filename, uploaded_at, document_type)"
            " VALUES (?, ?, ?, ?)",
            (document_id, filename, now(), document_type),
        )

    def get(self, document_id: str) -> Record | None:
        rows, _ = self._run("SELECT * FROM documents WHERE document_id = ?", (document_id,))
        return to_record(rows[0]) if rows else None

    def all(self) -> list[Record]:
        """Newest first."""
        rows, _ = self._run("SELECT * FROM documents ORDER BY uploaded_at DESC")
        return [to_record(row) for row in rows]

    def save_analysis(self, document_id: str, analysis: Analysis) -> bool:
        """Return False if there is already a decision. Its evidence must not change."""
        # "complete" and "notices" are worked out again when the result is loaded.
        data = analysis.model_dump_json(exclude={"result": {"complete", "notices"}})
        _, changed = self._run(
            "UPDATE documents SET analysis = ?, analysed_at = ?"
            " WHERE document_id = ? AND decision IS NULL",
            (data, now(), document_id),
        )
        return changed == 1

    def save_decision(
        self, seen: Record, decision: str, officer: str, note: str | None, complete: bool
    ) -> bool:
        """Save the human decision. Return False if the document changed since `seen`.

        One UPDATE checks and saves, so two officers can never both decide.
        """
        _, changed = self._run(
            "UPDATE documents SET decision = ?, officer = ?, note = ?,"
            " analysis_was_complete = ?, decided_at = ?"
            " WHERE document_id = ? AND decision IS NULL AND analysed_at = ?",
            (decision, officer, note, complete, now(), seen.document_id, seen.analysed_at),
        )
        return changed == 1
