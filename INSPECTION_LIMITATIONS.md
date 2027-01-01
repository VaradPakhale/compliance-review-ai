# Inspection limitations

Every limit below was confirmed by running the code with the fake AI, or is something not built or measured yet. The real AI was used to measure accuracy and for a small red-team test, not to test each limit below.

## What a result does not tell you

- **"Complete" does not mean "compliant".** It means every section got a valid answer. The AI can still miss a violation.
- **Accuracy is measured only on a small, invented set.** The scores, every mistake and the caveats are in [EVALUATION.md](EVALUATION.md). Every rule now has examples, but only a few each, so the score of one rule is only a hint. The documents are short, and real ones may give other results.
- **We check the quote, not the judgement.** An exact quote with a real rule is kept even if it does not break that rule.
- **The reason is not checked.** It is AI text and could say anything, even "This document is approved". That has no effect, and the review page labels it "Written by AI", but the officer could still be misled by it.
- **A quote can leave out a word that matters.** "guaranteed returns" is accepted from "not guaranteed returns". The officer must read the highlight in its sentence.

## Real violations that can be lost

- **Any difference in the quote discards the flag.** This includes a line break copied as a space, or a curly apostrophe copied as a straight one. Text with a line break inside sentences, as PDFs often have, is most at risk.
- **One-word quotes are discarded**, such as "Guaranteed!".
- **Violations spread over two sections can be missed.** The AI sees one section at a time.

Discarded flags are counted in the result. A section with discarded flags and no kept flags deserves a closer look.

## Sections that are not checked

- **An account number ending in 2210 blocks the rule "FINRA-2210".** The leak guard sees the account number in the rule text, so nothing is sent. Every section is "not checked", and trying again does not help.
- **The same happens if a client's surname is a capitalised word in our instructions or rules**, such as "False" or "Set".
- **One badly formed flag makes its section "partly checked".** The good flags are kept, but the bad one may have been a real violation. We do not guess what it meant.
- **Curly brackets in text around the AI's JSON make it unreadable.** We ask once more, then give up on that section.
- **After a usage limit (429) that retries cannot fix, the remaining sections are not sent.** Results already saved are still used.

## Sections and cost

- **A long paragraph is never split.** Text without blank lines becomes one section, however long it is.
- **A long outage is slow.** Sections are sent one at a time, and each can use up to 90 seconds of retries, plus one last call of up to 60 seconds.
- **Every rule is sent with every section.** This is fine for 10 rules but not for hundreds.

## Cache

- **A name the masker misses is in the cache too.** The AI quotes the text it was sent, so "Will Grace has zero risk" is saved with the name in it. The file is readable only by its owner but is not encrypted.
- **It cannot see a model change behind the same name.** If `GEMINI_MODEL` is an alias, such as a "latest" name, Google can change the model and old results are still used. Use `fresh=True` to get around this.
- **Mistakes are kept too.** If the AI missed a violation, the next run gives the same answer. Use `fresh=True` to ask again.
- **Nothing is ever removed.** Old results stay in `var/inspection_cache.db` until the file is deleted, which is always safe to do.

## Flags

- **Overlapping quotes for the same rule are both kept.** Only exact duplicates are removed.
