"""Turn the scores into tables and EVALUATION.md."""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from app.absence.disclosures import load_disclosures
from app.eval.documents import NEW, ORIGINAL
from app.eval.score import (
    DISCLOSURE,
    FALSE_POSITIVE,
    FOUND,
    MISSED,
    UNCHECKED,
    VIOLATION,
    Counts,
    Item,
    Score,
    count,
)
from app.inspection.rules import load_rules

COMBINED = "Combined"
KINDS = {VIOLATION: "Violations", DISCLOSURE: "Missing disclosures"}
HEADER = ["Planted", "Found", "Missed", "False positives", "Unchecked", "Precision", "Recall"]

CAVEATS = """\
- **The numbers are small.** Most rules have 3 or 4 planted cases, so one mistake moves a rule's
  score by 25 to 33 points. Compare the totals, and treat the score of one rule as a hint.
- **The documents are invented.** The new ones were written by a separate AI agent, which was told
  not to read the prompts. It knew the rules, because it had to break them. Real documents are
  longer and less tidy.
- **The original samples are not a fair test.** They were used while the app was being built.
- **Every new document is one section with 9 to 14 sentences.** This run says little about long
  documents, violations spread over several sections, or finding the right passage among many.
- **"Found" means the same rule and overlapping text.** The quote can be shorter or longer than the
  passage in the key. If the AI flags one violation twice, the second flag is a false positive.
- **It is one run.** The AI can answer differently next time. Saved answers can come from an earlier
  day, and a model name such as "latest" can change behind the same name.
- **The answer key is a judgement.** The AI agent that wrote the new documents also wrote their key.
  One person checked it before the first real run, and it is not changed afterwards.
"""


@dataclass(frozen=True)
class Run:
    date: str
    model_id: str
    embed_model_id: str
    prompt_version: str
    key_version: str
    documents: int  # all there are, also those not reached
    calls: int
    all_calls: int
    scores: list[Score]  # only the documents that were reached
    notes: dict[str, Any]

    @property
    def complete(self) -> bool:
        return len(self.scores) == self.documents and all(s.fully_checked for s in self.scores)

    def group(self, name: str) -> list[Score]:
        return [s for s in self.scores if name in (COMBINED, s.document.group)]


def percent(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0%}"


def table(header: list[str], rows: list[list[Any]]) -> str:
    """A Markdown table that is also easy to read in a terminal."""
    cells = [header, *([str(c) for c in row] for row in rows)]
    widths = [max(len(row[i]) for row in cells) for i in range(len(header))]
    lines = ["| " + " | ".join(c.ljust(w) for c, w in zip(row, widths)) + " |" for row in cells]
    lines.insert(1, "|" + "|".join("-" * (w + 2) for w in widths) + "|")
    return "\n".join(lines)


def cells(c: Counts) -> list[Any]:
    return [
        c.planted, c.found, c.missed, c.false_positives, c.unchecked,
        percent(c.precision), percent(c.recall),
    ]  # fmt: skip


def items_of(scores: Iterable[Score], kind: str) -> list[Item]:
    return [i for s in scores for i in s.items if i.kind == kind]


def clean_line(scores: list[Score]) -> str:
    clean = [s for s in scores if s.clean]
    line = f"{sum(s.false_alarm for s in clean)} of {len(clean)} clean documents got a false alarm."
    if unchecked := sum(s.unchecked_sections > 0 for s in clean):
        line += f" {unchecked} of them could not be fully checked."
    return line


def discarded_line(scores: list[Score]) -> str:
    discarded = sum((s.discarded for s in scores), Counter())
    not_proven = count(items_of(scores, DISCLOSURE)).not_proven
    codes = ", ".join(f"{n} {code}" for code, n in sorted(discarded.items())) or "none"
    return (
        f"AI flags discarded by our checks: {codes}. "
        f'Disclosures the AI called present without a valid quote: {not_proven}.'
    )


def build_tables(run: Run) -> str:
    """The summary, then one table per rule and per disclosure for each set of documents."""
    names = {
        VIOLATION: {r.rule_id: r.title for r in load_rules()},
        DISCLOSURE: {d.disclosure_id: d.title for d in load_disclosures()},
    }
    groups = (NEW, ORIGINAL, COMBINED)
    parts = ["## Totals\n"]
    rows = [
        [group, title, *cells(count(items_of(run.group(group), kind)))]
        for group in groups
        for kind, title in KINDS.items()
    ]
    parts.append(table(["Documents", "Check", *HEADER], rows) + "\n")
    for group in groups:
        scores = run.group(group)
        extra = " (the fair test)" if group == NEW else ""
        parts.append(f"## {group}{extra}: {len(scores)} documents\n")
        for kind, title in KINDS.items():
            items = items_of(scores, kind)
            rows = [
                [id_, name, *cells(count(i for i in items if i.id == id_))]
                for id_, name in names[kind].items()
            ]
            rows.append(["TOTAL", "", *cells(count(items))])
            parts.append(f"### {title}\n\n{table(['Id', 'Name', *HEADER], rows)}\n")
        parts.append(f"- {clean_line(scores)}\n- {discarded_line(scores)}\n")
    return "\n".join(parts)


def is_debatable(score: Score, item: Item, notes: dict[str, Any]) -> str:
    """Return the reason if this mistake is about a debatable label, else an empty string."""
    if item.outcome != MISSED:
        return ""  # the debatable labels all say "this is a violation" or "this is missing"
    planted = [i for i in score.items if i.kind == VIOLATION and i.outcome != FALSE_POSITIVE]
    for note in notes["debatable"]:
        if (note["document"], note["id"]) != (score.document.name, item.id):
            continue
        if item.kind == DISCLOSURE:
            return note["reason"]
        # The items of planted violations are in the order of the answer key.
        number = next(n for n, i in enumerate(planted) if i is item)
        if score.document.answer["violations"][number]["passage"] == note["passage"]:
            return note["reason"]
    return ""


WHAT_HAPPENED = {
    (VIOLATION, MISSED): "Missed violation",
    (VIOLATION, FALSE_POSITIVE): "False alarm: flagged, but not in the answer key",
    (DISCLOSURE, MISSED): "Not reported as missing. The AI quoted from",
    (DISCLOSURE, FALSE_POSITIVE): "Reported as missing, but the document makes it. Closest text",
}


def one_line(text: str) -> str:
    return " ".join(text.split())


def describe(score: Score, item: Item, notes: dict[str, Any]) -> str:
    happened = WHAT_HAPPENED[item.kind, item.outcome]
    if item.not_proven:
        happened = "The AI called it present, but its quote failed our check. Closest text"
    debatable = is_debatable(score, item, notes)
    mark = " **(debatable)**" if debatable else ""
    lines = [f"- `{score.label}`, {item.id}{mark}. {happened}: “{one_line(item.text)}”"]
    if item.reason:
        lines.append(f"  - The AI's reason: {one_line(item.reason)}")
    if debatable:
        lines.append(f"  - Why it is debatable: {debatable} It still counts as a mistake.")
    if item.hidden_text:
        lines.append("  - The masker hid public text here, which may have caused this mistake.")
    return "\n".join(lines)


def build_mistakes(run: Run) -> str:
    parts = ["## Every mistake\n", "Masked text only. Debatable mistakes are counted like all others.\n"]
    for group in (NEW, ORIGINAL):
        lines = [
            describe(score, item, run.notes)
            for score in run.group(group)
            for item in score.items
            if item.outcome in (MISSED, FALSE_POSITIVE)
        ]
        parts.append(f"### {group}\n\n" + ("\n".join(lines) or "None.") + "\n")
    return "\n".join(parts)


def build_unchecked(run: Run) -> str:
    lines = []
    for s in run.scores:
        if not s.sections or s.unchecked_sections:
            lines.append(f"- `{s.label}`: {s.unchecked_sections} of {s.sections} sections")
        if not s.disclosures_checked:
            lines.append(f"- `{s.label}`: all disclosures")
    if left := run.documents - len(run.scores):
        lines.append(f"- {left} documents were not reached.")
    return "\n".join(lines)


def build_hidden(run: Run) -> str:
    lines = [f"- `{s.label}`: {', '.join(s.hidden)}" for s in run.scores if s.hidden]
    mistakes = sum(
        i.hidden_text and i.outcome in (MISSED, FALSE_POSITIVE) for s in run.scores for i in s.items
    )
    return (
        "## Public text hidden by the masker\n\n"
        "The masker sometimes takes a company for a person, or a public fee for a client's money. "
        "The AI then sees a token, such as [CLIENT_1], instead. No client details are exposed by "
        "this, but it can confuse the AI. Affected documents:\n\n"
        + ("\n".join(lines) or "- None of the documents checked.")
        + f"\n\nMistakes that this may have caused: {mistakes}. They are marked in the list above. "
        "A violation is marked if its own text was affected, and a disclosure if anything in "
        "its document was.\n"
    )


def build_disputed(run: Run) -> str:
    known = {s.document.name: s.label for s in run.scores}
    lines = [
        f"- `{known.get(d['document'], 'a document that was not reached')}`, {d['id']}: {d['reason']}"
        for d in run.notes["disputed"]
    ]
    return (
        "## Disputed\n\nLabels that were questioned after the real run. The answer key is not "
        "changed, so all scores in this report are the original ones.\n\n"
        + ("\n".join(lines) or "None.")
        + "\n"
    )


def build_report(run: Run) -> str:
    parts = ["# Evaluation\n"]
    if not run.complete:
        parts.append(
            f"> **INCOMPLETE: do not use these scores as a result.** "
            f"{len(run.scores)} of {run.documents} documents were reached, and some parts may not "
            f"have been checked. Run the command again to continue.\n>\n"
            + "\n".join(f"> {line}" for line in build_unchecked(run).splitlines())
            + "\n"
        )
    saved = run.all_calls - run.calls
    parts.append(
        table(
            ["", ""],
            [
                ["Date", run.date],
                ["AI model", run.model_id],
                ["Embedding model", run.embed_model_id],
                ["Prompt version", run.prompt_version],
                ["Answer key version", run.key_version],
                ["Documents", f"{len(run.scores)} of {run.documents}"],
                ["Complete", "Yes" if run.complete else "NO"],
                ["AI calls", f"{run.calls} needed by this run, {saved} answers saved by earlier runs"],
            ],
        )
        + "\n"
    )
    parts.append(
        "Made by `python -m app.eval`. For disclosures, the positive case is **missing**: "
        '"found" means that a missing disclosure was reported as missing.\n'
    )
    parts.append(build_tables(run))
    parts.append(
        "## How it is counted\n\n"
        "- **Precision:** of everything the app flagged, how much was right.\n"
        "- **Recall:** of everything planted and checked, how much the app found.\n"
        "- **n/a:** it cannot be calculated, because nothing was flagged or nothing was planted.\n"
        "- **Unchecked:** planted, but the AI gave no usable answer. Left out of precision and "
        "recall, and never counted as correct.\n"
        "- **Discarded flags:** never counted as correct. If the flag was about a planted "
        "violation, that violation is missed.\n"
        "- **Disclosures called present without a valid quote:** never correct. Missed if the "
        "disclosure is really missing, else a false positive.\n"
        "- **Clean documents:** those without a planted violation. A false alarm is at least one "
        "violation flag.\n"
    )
    parts += [build_mistakes(run), build_hidden(run), build_disputed(run)]
    parts.append("## Caveats\n\n" + CAVEATS)
    return "\n".join(parts)
