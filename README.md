# compliance-review-ai

## Start the API

    .venv/bin/python -m app.api

It runs on http://127.0.0.1:8000. There is no login, so the officer name on a decision is not proof of who made it.

Only plain text (.txt) files are supported. PDF, Word and Excel files are refused.

## Test the AI against tricks

    .venv/bin/python -m app.dev.redteam

It sends 6 invented documents that hold both a violation and an order to ignore it, with at most 8 AI calls. `SECURITY_TESTS.md` lists every attack, what happens and what is still open.

## Measure the AI

    .venv/bin/python -m app.eval        (or: npm run eval)

It checks 24 test documents with the real AI, prints the scores and writes `EVALUATION.md`. A full run makes about 70 AI calls, and the exact number is printed first. Every answer is saved in `var/eval_cache.db`, so after a usage limit you can run the same command again to continue. To ask everything again, add `--fresh` (with npm: `npm run eval -- --fresh`).

The answer key in `data/eval/` is fixed. If you disagree with a label, add it to `disputed` in `data/eval/notes.json`. It is then listed in the report, and the score stays the same.
