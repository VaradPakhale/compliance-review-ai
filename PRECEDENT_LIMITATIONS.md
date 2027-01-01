# Similar past decisions: limitations

Every limit below was confirmed by running the code offline, is a direct result of how it is built, or is marked as not measured. The scores come from real embeddings that the evaluation run had saved. The panel itself was used with the real AI on 2026-12-31 and 2027-01-01, with only a few documents. It worked, and every match it showed was weak.

## Scores

Measured on 21 invented documents with `gemini-embedding-2`, using the app's own lookup code and no new AI calls:

| Pairs | Number of pairs | Lowest | Median | Highest | 0.97 or more |
|---|---|---|---|---|---|
| Same document type | 45 | 0.908 | 0.950 | 0.977 | 7 |
| Different document type | 165 | 0.864 | 0.943 | 0.969 | 0 |

- **A high number means little.** 0.94 is normal for two documents of different types. This is why the page says "Weak match" or "Close match" next to every score.
- **0.97 is a rough limit.** It is just above the highest score of two different types. It comes from 21 short, invented documents, so real documents may need another value. It is `WEAK_BELOW` in `app/precedent/lookup.py`.
- **Most matches will be called weak.** For 15 of the 21 documents, even the best match was below 0.97.
- **The best match can be another type of document.** This happened for 7 of the 21.
- **Another embedding model needs a new measurement.** Its scores have another scale. Old and new scores are never mixed, but the limit does not change by itself.
- **Similar does not mean the same verdict.** The score is about words and subject. One forbidden sentence can decide a review, but it is only one part of the average.

## What the officer sees

- **We do not know if the panel is useful.** This has not been measured. In the few real uses it never showed a close match.
- **Past decisions can be wrong.** Nothing checks them, and three similar mistakes look like agreement.
- **An officer can still be influenced.** The tests prove that past decisions do not reach the AI. They cannot prove that a person is not swayed. The panel is closed until the officer opens it.
- **There is no login**, so the officer name on a card is not proof of who decided.
- **Rules and missing disclosures are what the AI reported**, not the reason for the decision. The officer may have had another one.
- **It is a picture of that time.** If the rules have changed since, the past decision has not.

## Client details in notes

- **The masker can miss a name.** A note is masked with the names and values saved for that past document, each separate word of those names, and the automatic check. Nicknames and names of other people can stay.
- **Ordinary words can be hidden too.** For the client "Will Price", "The price will change" becomes "The [CLIENT_1] [CLIENT_1] change". The link shows the full note.
- **Descriptions are not hidden.** "Her brother runs the bakery on Main Street" stays as it is.
- **The officer's name is not masked**, because the card must show who decided.
- **The link opens the full past document**, with its file name, client details and original note. Any user of this app can do that already from the list.

## Documents that are not compared

- **At most 5 past documents get a new embedding each time the panel opens**, newest decision first. The panel says how many are left.
- **Documents that Google always refuses use up those 5 places.** With five such documents among the newest, older ones without an embedding were never compared, and every opening made five useless calls.
- **For a long document that needs its own request, only up to 100 sentences are used**, spread evenly over the text. Its score can differ a little from one based on every sentence. The size of this difference is not measured.

## AI usage and speed

- **Embeddings count towards the same Google usage limit** as the analysis. The most that one opening asks for is 6 requests, plus retries. Usually it is none, because the disclosure check has already saved them.
- **If Google is slow or down, the panel can load for over a minute**, because a failed call is tried again for up to 90 seconds. The decision buttons keep working.
- **Every opening reads all past decisions.** With 1,001 decided documents of one short page, this took about 0.6 seconds. Longer analyses will take more.
- **`var/precedent_cache.db` holds only numbers and hashed ids.** It is safe to delete, but documents of type "Other" then need a new request each.
