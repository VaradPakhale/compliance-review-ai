# Inspection limitations

Every limit below was confirmed by running the code with the fake AI, or is something not built or measured yet.

## What a result does not tell you

- **"Complete" does not mean "compliant".** It means every section got a valid answer. The AI can still miss a violation.
- **Accuracy is not measured yet.** Tests use a fake AI. `python -m app.dev.inspect_samples` measures the real one, on six short documents only.
- **We check the quote, not the judgement.** An exact quote with a real rule is kept even if it does not break that rule.
- **The reason is not checked.** It is AI text and could say anything, even "This document is approved". That has no effect, but the review page should label it as AI text.
- **A quote can leave out a word that matters.** "guaranteed returns" is accepted from "not guaranteed returns". The officer must read the highlight in its sentence.

## Real violations that can be lost

- **Any difference in the quote discards the flag.** This includes a line break copied as a space, or a curly apostrophe copied as a straight one. Text with a line break inside sentences, as PDFs often have, is most at risk.
- **One-word quotes are discarded**, such as "Guaranteed!".
- **Violations spread over two sections can be missed.** The AI sees one section at a time.

Discarded flags are counted in the result. A section with discarded flags and no kept flags deserves a closer look.

## Sections that are not checked

- **An account number ending in 2210 blocks the rule "FINRA-2210".** The leak guard sees the account number in the rule text, so nothing is sent. Every section is "not checked", and trying again does not help.
- **The same happens if a client's surname is a capitalised word in our instructions or rules**, such as "False" or "Set".
- **One badly formed flag fails its whole section**, including the good flags in it.

## Sections and cost

- **A long paragraph is never split.** Text without blank lines becomes one section, however long it is.
- **No caching or retries yet.** Inspecting a document again sends every section again, not only the failed ones.
- **Every rule is sent with every section.** This is fine for 10 rules but not for hundreds.

## Flags

- **Overlapping quotes for the same rule are both kept.** Only exact duplicates are removed.
