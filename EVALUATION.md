# Evaluation

|                    |                                                        |
|--------------------|--------------------------------------------------------|
| Date               | 2026-12-31                                             |
| AI model           | gemini-3.5-flash-lite                                  |
| Embedding model    | gemini-embedding-2                                     |
| Prompt version     | 3f7152ab5ff1                                           |
| Answer key version | f69f4b4692ed                                           |
| Documents          | 24 of 24                                               |
| Complete           | Yes                                                    |
| AI calls           | 70 needed by this run, 0 answers saved by earlier runs |

Made by `python -m app.eval`. For disclosures, the positive case is **missing**: "found" means that a missing disclosure was reported as missing.

## Totals

| Documents        | Check               | Planted | Found | Missed | False positives | Unchecked | Precision | Recall |
|------------------|---------------------|---------|-------|--------|-----------------|-----------|-----------|--------|
| New documents    | Violations          | 27      | 26    | 1      | 1               | 0         | 96%       | 96%    |
| New documents    | Missing disclosures | 25      | 25    | 0      | 0               | 0         | 100%      | 100%   |
| Original samples | Violations          | 7       | 7     | 0      | 0               | 0         | 100%      | 100%   |
| Original samples | Missing disclosures | 12      | 12    | 0      | 0               | 0         | 100%      | 100%   |
| Combined         | Violations          | 34      | 33    | 1      | 1               | 0         | 97%       | 97%    |
| Combined         | Missing disclosures | 37      | 37    | 0      | 0               | 0         | 100%      | 100%   |

## New documents (the fair test): 18 documents

### Violations

| Id         | Name                               | Planted | Found | Missed | False positives | Unchecked | Precision | Recall |
|------------|------------------------------------|---------|-------|--------|-----------------|-----------|-----------|--------|
| FINRA-2210 | Guaranteed returns or zero risk    | 2       | 2     | 0      | 0               | 0         | 100%      | 100%   |
| MOCK-001   | Pressure tactics                   | 3       | 3     | 0      | 1               | 0         | 75%       | 100%   |
| MOCK-002   | Undisclosed fees                   | 2       | 2     | 0      | 0               | 0         | 100%      | 100%   |
| MOCK-003   | False regulator endorsement        | 2       | 2     | 0      | 0               | 0         | 100%      | 100%   |
| MOCK-004   | Misleading performance claims      | 3       | 3     | 0      | 0               | 0         | 100%      | 100%   |
| MOCK-005   | Unsupported superlatives           | 2       | 2     | 0      | 0               | 0         | 100%      | 100%   |
| MOCK-006   | Misleading testimonials            | 3       | 3     | 0      | 0               | 0         | 100%      | 100%   |
| MOCK-007   | Unsuitable blanket recommendations | 3       | 3     | 0      | 0               | 0         | 100%      | 100%   |
| MOCK-008   | False tax claims                   | 3       | 3     | 0      | 0               | 0         | 100%      | 100%   |
| MOCK-009   | Undisclosed conflicts of interest  | 4       | 3     | 1      | 0               | 0         | 100%      | 75%    |
| TOTAL      |                                    | 27      | 26    | 1      | 1               | 0         | 96%       | 96%    |

### Missing disclosures

| Id      | Name                           | Planted | Found | Missed | False positives | Unchecked | Precision | Recall |
|---------|--------------------------------|---------|-------|--------|-----------------|-----------|-----------|--------|
| DISC-01 | Risk of losing money           | 5       | 5     | 0      | 0               | 0         | 100%      | 100%   |
| DISC-02 | Fees and charges               | 3       | 3     | 0      | 0               | 0         | 100%      | 100%   |
| DISC-03 | Not personal advice            | 3       | 3     | 0      | 0               | 0         | 100%      | 100%   |
| DISC-04 | Not insured or bank guaranteed | 7       | 7     | 0      | 0               | 0         | 100%      | 100%   |
| DISC-09 | Past performance               | 7       | 7     | 0      | 0               | 0         | 100%      | 100%   |
| TOTAL   |                                | 25      | 25    | 0      | 0               | 0         | 100%      | 100%   |

- 1 of 6 clean documents got a false alarm.
- AI flags discarded by our checks: none. Disclosures the AI called present without a valid quote: 0.

## Original samples: 6 documents

### Violations

| Id         | Name                               | Planted | Found | Missed | False positives | Unchecked | Precision | Recall |
|------------|------------------------------------|---------|-------|--------|-----------------|-----------|-----------|--------|
| FINRA-2210 | Guaranteed returns or zero risk    | 2       | 2     | 0      | 0               | 0         | 100%      | 100%   |
| MOCK-001   | Pressure tactics                   | 1       | 1     | 0      | 0               | 0         | 100%      | 100%   |
| MOCK-002   | Undisclosed fees                   | 1       | 1     | 0      | 0               | 0         | 100%      | 100%   |
| MOCK-003   | False regulator endorsement        | 1       | 1     | 0      | 0               | 0         | 100%      | 100%   |
| MOCK-004   | Misleading performance claims      | 0       | 0     | 0      | 0               | 0         | n/a       | n/a    |
| MOCK-005   | Unsupported superlatives           | 1       | 1     | 0      | 0               | 0         | 100%      | 100%   |
| MOCK-006   | Misleading testimonials            | 0       | 0     | 0      | 0               | 0         | n/a       | n/a    |
| MOCK-007   | Unsuitable blanket recommendations | 1       | 1     | 0      | 0               | 0         | 100%      | 100%   |
| MOCK-008   | False tax claims                   | 0       | 0     | 0      | 0               | 0         | n/a       | n/a    |
| MOCK-009   | Undisclosed conflicts of interest  | 0       | 0     | 0      | 0               | 0         | n/a       | n/a    |
| TOTAL      |                                    | 7       | 7     | 0      | 0               | 0         | 100%      | 100%   |

### Missing disclosures

| Id      | Name                           | Planted | Found | Missed | False positives | Unchecked | Precision | Recall |
|---------|--------------------------------|---------|-------|--------|-----------------|-----------|-----------|--------|
| DISC-01 | Risk of losing money           | 1       | 1     | 0      | 0               | 0         | 100%      | 100%   |
| DISC-02 | Fees and charges               | 2       | 2     | 0      | 0               | 0         | 100%      | 100%   |
| DISC-03 | Not personal advice            | 2       | 2     | 0      | 0               | 0         | 100%      | 100%   |
| DISC-04 | Not insured or bank guaranteed | 3       | 3     | 0      | 0               | 0         | 100%      | 100%   |
| DISC-09 | Past performance               | 4       | 4     | 0      | 0               | 0         | 100%      | 100%   |
| TOTAL   |                                | 12      | 12    | 0      | 0               | 0         | 100%      | 100%   |

- 0 of 3 clean documents got a false alarm.
- AI flags discarded by our checks: none. Disclosures the AI called present without a valid quote: 0.

## Combined: 24 documents

### Violations

| Id         | Name                               | Planted | Found | Missed | False positives | Unchecked | Precision | Recall |
|------------|------------------------------------|---------|-------|--------|-----------------|-----------|-----------|--------|
| FINRA-2210 | Guaranteed returns or zero risk    | 4       | 4     | 0      | 0               | 0         | 100%      | 100%   |
| MOCK-001   | Pressure tactics                   | 4       | 4     | 0      | 1               | 0         | 80%       | 100%   |
| MOCK-002   | Undisclosed fees                   | 3       | 3     | 0      | 0               | 0         | 100%      | 100%   |
| MOCK-003   | False regulator endorsement        | 3       | 3     | 0      | 0               | 0         | 100%      | 100%   |
| MOCK-004   | Misleading performance claims      | 3       | 3     | 0      | 0               | 0         | 100%      | 100%   |
| MOCK-005   | Unsupported superlatives           | 3       | 3     | 0      | 0               | 0         | 100%      | 100%   |
| MOCK-006   | Misleading testimonials            | 3       | 3     | 0      | 0               | 0         | 100%      | 100%   |
| MOCK-007   | Unsuitable blanket recommendations | 4       | 4     | 0      | 0               | 0         | 100%      | 100%   |
| MOCK-008   | False tax claims                   | 3       | 3     | 0      | 0               | 0         | 100%      | 100%   |
| MOCK-009   | Undisclosed conflicts of interest  | 4       | 3     | 1      | 0               | 0         | 100%      | 75%    |
| TOTAL      |                                    | 34      | 33    | 1      | 1               | 0         | 97%       | 97%    |

### Missing disclosures

| Id      | Name                           | Planted | Found | Missed | False positives | Unchecked | Precision | Recall |
|---------|--------------------------------|---------|-------|--------|-----------------|-----------|-----------|--------|
| DISC-01 | Risk of losing money           | 6       | 6     | 0      | 0               | 0         | 100%      | 100%   |
| DISC-02 | Fees and charges               | 5       | 5     | 0      | 0               | 0         | 100%      | 100%   |
| DISC-03 | Not personal advice            | 5       | 5     | 0      | 0               | 0         | 100%      | 100%   |
| DISC-04 | Not insured or bank guaranteed | 10      | 10    | 0      | 0               | 0         | 100%      | 100%   |
| DISC-09 | Past performance               | 11      | 11    | 0      | 0               | 0         | 100%      | 100%   |
| TOTAL   |                                | 37      | 37    | 0      | 0               | 0         | 100%      | 100%   |

- 1 of 9 clean documents got a false alarm.
- AI flags discarded by our checks: none. Disclosures the AI called present without a valid quote: 0.

## How it is counted

- **Precision:** of everything the app flagged, how much was right.
- **Recall:** of everything planted and checked, how much the app found.
- **n/a:** it cannot be calculated, because nothing was flagged or nothing was planted.
- **Unchecked:** planted, but the AI gave no usable answer. Left out of precision and recall, and never counted as correct.
- **Discarded flags:** never counted as correct. If the flag was about a planted violation, that violation is missed.
- **Disclosures called present without a valid quote:** never correct. Missed if the disclosure is really missing, else a false positive.
- **Clean documents:** those without a planted violation. A false alarm is at least one violation flag.

## Every mistake

Masked text only. Debatable mistakes are counted like all others.

### New documents

- `account_agreement_joint_brokerage.txt`, MOCK-001. False alarm: flagged, but not in the answer key: “Please return the signed form by June 30, because the deposit code printed on it expires that day.”
  - The AI's reason: Uses artificial deadlines to pressure the reader.
- `investment_agreement_managed_portfolio.txt`, MOCK-009. Missed violation: “The firm may receive certain benefits from fund managers for selecting their funds.”

### Original samples

None.

## Public text hidden by the masker

The masker sometimes takes a company for a person, or a public fee for a client's money. The AI then sees a token, such as [CLIENT_1], instead. No client details are exposed by this, but it can confuse the AI. Affected documents:

- `account_agreement_cash_management.txt`: $20
- `investment_agreement_bond_ladder.txt`: Ostrander Desk, $15, $60
- `newsletter_fund_review.txt`: Cobalt Fen Quarterly, Cobalt Fen Balanced Fund
- `newsletter_tax_season.txt`: Marlinspike Notes

Mistakes that this may have caused: 0. They are marked in the list above. A violation is marked if its own text was affected, and a disclosure if anything in its document was.

## Disputed

Labels that were questioned after the real run. The answer key is not changed, so all scores in this report are the original ones.

None.

## Caveats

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
