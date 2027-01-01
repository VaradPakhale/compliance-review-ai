# Missing disclosure limitations

Every limit below was confirmed by running the code offline with the fake AI, or is something not built or measured yet. The real AI and the real embedding model have since been used for this part, in the evaluation. That run measured accuracy. It did not test each limit below.

## What a result does not tell you

- **Accuracy is measured only on a small, invented set.** The scores and their caveats are in [EVALUATION.md](EVALUATION.md). The documents are short, so they say little about finding the right passage in a long one. Real documents may give other results.
- **The disclosures are simplified mocks.** Five invented requirements are not legal advice, and "found" does not mean "compliant".
- **We check the quote, not the judgement.** If the AI wrongly says that "Past performance guarantees future results" makes DISC-09, the quote is real and it is shown as found. This is why the page lists every found disclosure with its whole sentence. The officer must read it.
- **The distance decides nothing.** It only chooses what the AI reads and is shown to the officer. We have no tested limit for "close", and scores from different embedding models cannot be compared.

## Real disclosures that can be reported as missing or not proven

- **A disclosure written over two sentences.** The AI may quote from one passage only, so a quote that joins two is refused and the card says the AI could not prove it.
- **A line break inside the sentence that the AI copies as a space.** The quote is refused, as in the inspection. Text from PDFs is most at risk.
- **A disclosure that is not among the 3 closest passages.** The AI never sees it. This is more likely if many other sentences use the same words.
- **Sentences are split by simple rules.** "U.S. Government" is cut after "U.S.", so the AI gets half a sentence.

## Disclosures that are not checked

- **All or nothing.** There is one AI call per document. If it fails, or skips one disclosure, none of them is checked.
- **A client whose surname is a capitalised word in our wording**, such as "Past", "Risk" or "Fees". The leak guard blocks the request, and trying again does not help.
- **Documents added before document types existed.** They open, but count as incomplete until they are uploaded again. The old copy stays in the list.

## Document types

- **The officer's choice is trusted.** If a newsletter is uploaded as "Other", nothing is checked and it can still be "complete". The type cannot be changed later.
- **Each type has one fixed list.** A newsletter that never mentions performance still needs DISC-09.

## Google's embedding service

- **We send at most 100 texts in one request.** Google's guide gives no limit, so 100 is our own careful choice.
- **It is not documented if 100 texts count as one request or 100** for the usage limit.
- **Very long passages may be cut off by Google.** The guide gives a limit of 8,192 tokens and does not say if it is for each text or the whole request. Text without punctuation or blank lines is one passage, however long it is.

## Cache and speed

- **The cache grows faster than before.** A test document of 95,000 characters added about 4 MB of embeddings. Nothing is ever removed, but the file is safe to delete.
- **A long document is slower.** Preparing that same document took about 3.5 seconds, not counting the time Google needs.
- **The limits of the inspection cache apply here too**, such as a name that the masker missed and mistakes that are kept until a fresh analysis.
