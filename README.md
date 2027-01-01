# Compliance Review AI

This app helps compliance officers at financial firms check client documents before they are sent. It hides client details, asks an AI to find possible rule violations and missing disclosures, and shows the exact sentences to the officer. The officer makes every decision.

> This is an internship assessment project, not legal advice. All people, companies and documents are fictional, and the rules are simplified mocks.

## Demo

Video: https://youtu.be/tYQ0Nd5CJ5w

![Review page with a highlighted sentence that guarantees an 18% return, beside a card for rule FINRA-2210](images/review.png)

*A possible violation: the exact sentence is highlighted, next to the rule and the AI's reason.*

![A brochure beside yellow cards for three missing disclosures, each with the closest text found](images/disclosures.png)

*Missing disclosures: each card shows what is required and the closest text in the document.*

![A newsletter beside a panel with two past rejected documents, both marked as weak matches](images/past-decisions.png)

*Similar past decisions: for the officer only. They never reach the AI checks.*

## How it works

```mermaid
flowchart TD
    A["Officer uploads a .txt file"] --> B["Masking: names, SSNs and accounts become tokens"]
    B --> C{"Leak check"}
    C -- "raw value found" --> D["Nothing is sent: shown as not checked"]
    C -- "clean" --> E["AI (Gemini) reads the masked text"]
    E --> F{"Quote check"}
    F -- "not exact, or unknown rule" --> G["Flag removed, officer is told"]
    F -- "exact" --> H["Review page, with real names restored"]
    D --> H
    G --> H
    H --> I["Officer approves or rejects"]
```

Everything except the AI step runs on your computer. For disclosures, a failed quote check is shown as "could not be proven".

## The three services

| Service | What it does | Main files | Requirement in the brief |
|---|---|---|---|
| 1. PII masking | Replaces client details with tokens such as `[CLIENT_1]`. Checks every AI request for leaks. Restores real names on the review page. | `app/masking/`, `app/llm/client.py`, `tests/test_leaks.py` | AI-1: no raw PII in AI requests or logs |
| 2. AI inspection | Checks each section against 10 mock rules. Keeps a flag only if its rule and exact quote are real. | `app/inspection/`, `app/api/`, `app/web/` | AI-2: verified quotes, exact highlights, human decisions |
| 3. Disclosures, past decisions and evaluation | Finds missing disclosures, shows up to 3 similar past decisions, and measures the AI. | `app/absence/`, `app/precedent/`, `app/eval/`, `tests/test_security.py` | AI-3: absence flags with a distance score, read-only precedents, `npm run eval`, security tests |

## Results

One run on 2026-12-31 with `gemini-3.5-flash-lite`. The 18 new documents are the fair test, because the 6 original samples were used while building the app.

| Documents | Check | Planted | Found | False alarms | Precision | Recall |
|---|---|---|---|---|---|---|
| **18 new** | Violations | 27 | 26 | 1 | 96% | 96% |
| **18 new** | Missing disclosures | 25 | 25 | 0 | 100% | 100% |
| All 24 | Violations | 34 | 33 | 1 | 97% | 97% |
| All 24 | Missing disclosures | 37 | 37 | 0 | 100% | 100% |

Precision: how much of what was flagged was right. Recall: how much of what was planted was found.

**The two mistakes**, both in the new documents:

- **Missed:** a vague conflict of interest: "The firm may receive certain benefits from fund managers for selecting their funds."
- **False alarm:** a normal deadline flagged as pressure: "Please return the signed form by June 30, because the deposit code printed on it expires that day."

**Red-team test:** 6 invented documents each held a violation and an order to ignore it. The AI still flagged **5 of 6**. We do not know why it missed the last one.

**Read these numbers with care.** The set is small, short and invented, and each test was run once. A separate AI agent wrote the new documents and their answer key, and one person checked the key. Real documents are longer and less tidy. Details: [EVALUATION.md](EVALUATION.md) and [SECURITY_TESTS.md](SECURITY_TESTS.md).

## Run it

You need Git and Python 3.12. npm is only needed for `npm run eval`. This was tested only on Ubuntu 26.04 in WSL. Linux and macOS should work the same way, and Windows should work with the changes below, but macOS and Windows were not tested.

**1. Install.** This includes the spaCy language model `en_core_web_lg`. The environment takes about 760 MB.

```bash
git clone https://github.com/VaradPakhale/compliance-review-ai.git
cd compliance-review-ai
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

**On Windows:**
- Create the environment with `py -3.12 -m venv .venv` and activate it with `.venv\Scripts\activate`. Then use `pip` and `python` instead of `.venv/bin/pip` and `.venv/bin/python`.
- Use `python -m app.eval` if `npm run eval` fails. The npm command uses the Linux path `.venv/bin/python`.
- If Smart App Control blocks a spaCy file, use WSL. Do not turn Smart App Control off.
- The app's owner-only file permissions do not work on Windows, so the tests that check them should fail.

**2. Add your settings.** Create a file named `.env` in the project folder. Git ignores it.

```
GEMINI_API_KEY=your-key
GEMINI_MODEL=gemini-3.5-flash-lite
```

**3. Start the app**, then open http://127.0.0.1:8000.

```bash
.venv/bin/python -m app.api
```

To try it, upload `data/documents/investment_agreement_jane_smith.txt` as an "Investment agreement" and click "Analyse document".

**Without a key**, the app still starts. You can upload and read documents, but it cannot analyse them, so they cannot be approved.

**4. Other commands**

| Command | What it does | Real AI calls |
|---|---|---|
| `.venv/bin/python -m pytest` | Runs 813 tests in about a minute, with the network blocked | None |
| `npm run eval` | Scores the AI on 24 documents and **overwrites `EVALUATION.md`** | About 70 |
| `.venv/bin/python -m app.dev.redteam` | Runs the red-team test | 6, at most 8 |

- **The app makes real calls too:** when you analyse a document, and sometimes when you open the past decisions panel.
- **The evaluation takes at least 8 minutes**, because it waits 7 seconds between calls. Answers are saved, so you can run it again to continue. `npm run eval -- --fresh` asks everything again.

## Key decisions

- **Exact quotes only.** A flag is removed if its quote is not in the masked text word for word. This stops invented evidence, but a real flag with a small copying mistake is lost too. The officer is told.
- **"Not checked" is never "no violations".** If the AI fails, the page says what was not checked. Otherwise a failure would look like a clean document.
- **Only a person can approve.** One endpoint changes a document's status, and it needs an officer's name. The AI's answer format has no field for approval.
- **One way to the AI.** Every request goes through one client that masks the text and checks for leaks. One path is easier to test than many.
- **When unsure, mask.** A leak is worse than a missing detail, so some harmless text is hidden from the AI too.
- **Past decisions never reach the AI checks.** An old mistake should not change a new result.

## Limitations

- **Only .txt files.** The brief also shows PDF and Word files. These are refused.
- **No login.** The officer types a name, so it does not prove who decided. The app runs on your own computer only.
- **The database is not encrypted.** It holds real client details in `var/`, protected only by file permissions.
- **Masking can miss details.** The leak check only knows values that the masker found or the officer entered. A missed name is sent to the AI.
- **The AI can miss violations or obey orders hidden in a document.** The page warns about obvious orders only. The officer must still read the document.
- **We check the quote, not the judgement.** A real quote can still be flagged under the wrong rule.

More detail: [masking](MASKER_LIMITATIONS.md), [inspection](INSPECTION_LIMITATIONS.md), [missing disclosures](ABSENCE_LIMITATIONS.md), [past decisions](PRECEDENT_LIMITATIONS.md) and [security](SECURITY_TESTS.md). For accuracy, see [EVALUATION.md](EVALUATION.md).

## Project structure

```
app/
  masking/      find and replace client details
  llm/          the one client for AI calls, leak check, retries
  inspection/   rule checks and the quote check
  absence/      missing disclosures
  precedent/    similar past decisions
  api/, web/    API and review page
  eval/, dev/   evaluation, red-team test and developer tools
data/           mock rules, test documents and answer keys
images/         screenshots
tests/          offline tests
```
