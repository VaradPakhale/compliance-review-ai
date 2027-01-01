# Masker limitations

Every limit below was confirmed by running the code on invented text, unless it says otherwise.

## What can leak

| What | Example that stays visible | Why |
|---|---|---|
| Names Presidio misses | "Will Grace signed." | The language model does not see a name. Entering client names at upload (`known_names`) fixes this. |
| First name alone | "Will called." even if "Will Mercer" was entered | Many first names are ordinary words, so we rely on Presidio for these. |
| Company named after a client | "Helen Price LLC paid $300." | Company names are kept on purpose. The name is masked if Helen Price is also found elsewhere in the document or entered in `known_names`. |
| Amounts with no clue nearby | "That comes to $7,250." | No client, client word or finance word in the sentence. |
| Client amounts beside a market word | "Investors hold $5,000, your balance." | The market word protects the figure. |
| Amounts without a currency sign | "Portfolio value: 125,000", "five thousand dollars" | We only look for digits with a currency sign or word. |
| Unusual addresses | "42 Birchwood, Dover", UK postcodes | The rules expect US addresses with a street type or a ZIP code. |
| Some birth dates | "born in 1961", "born in Dover, Delaware on April 12, 1961" | We need a full date, with no comma between the birth word and the date. |
| Numbers without context | "Reference 912447086", "SSN ending in 7086", "555-0147" | They look like any other number. |
| Types we do not look for | Passport numbers, IBANs | Not built. |
| Some disguised or split values | "1234567O" with a letter O, an email split at a dot | See `SECURITY_TESTS.md` for the full list. |
| Names with an emoji inside them | "Price" in "Helen (emoji) Price", "ddad" in "Omar Ha(emoji)ddad" | The name is cut into pieces that the language model does not always see. Entering client names fixes the first case, but not an emoji inside a word. |
| Tables without clear headers | "Smith,Jane,987654321" leaves "Smith" | Only clear header words and cells with only a long number are used. |

## What is masked or labelled wrongly

When unsure we mask, because a leak is worse than a missing detail.

- **Market figures in a sentence that names a client:** "Helen Price asked about the $12 billion bond market."
- **General amounts next to a clue word:** "The minimum deposit is $500", if the document names a client.
- **Anything equal to a client's value:** every use is masked. If a client paid $500, a "$500" trading fee is hidden too. "Price Advisors" becomes "[CLIENT_1] Advisors" if Helen Price is a client.
- **Companies ending in an everyday word:** "Martin Ellery Capital" becomes "[CLIENT_1] Capital", because "Helen Price Capital gains" looks the same.
- **Ordinary words that match a surname and start with a capital:** "Price is what you pay", if Helen Price is a client.
- **Codes that look like accounts:** "ISO-27001" becomes an account.
- **Wrong label:** a bank routing number became a phone, and part of a UK address became a client.
- **Long numbers that pass the card checksum by chance** become cards.
- **An ordinary word before several emoji:** "Café" followed by two emoji became a client.
- **Any table cell with only 8 to 17 digits** becomes an account.
- **Kinds of clients in a client table:** in "Client | Balance", the row "Retail" becomes a client, and so does "Retail" in the rest of the document.
- **Neighbouring cells can share one token**, such as a name and a birth date. Nothing leaks, but the label is wrong.
- **Everyone is a CLIENT**, including advisers and officials.
- **One person can get two tokens:** "Ms. de la Cruz" is not linked to "Anna de la Cruz". Plain "Daniel Hayes" is kept separate if both "Daniel J." and "Daniel K. Hayes" appear.

## Storage and display

- **The database is not encrypted.** It holds raw PII, protected only by file permissions (owner-only).
- **The saved list of values is cleaned.** A name written with a Cyrillic letter is saved in normal letters. The saved spans keep the exact original.
- **`unmask_text()` can change the wording.** "Mr. Hayes" comes back as "Mr. Daniel Hayes". Use the saved spans for exact text and highlights.

## AI gateway

**What it does not catch**
- **The final guard only knows saved values.** If the masker misses a name, the guard misses it too, and the name is sent.
- **Instructions are checked, not masked.** PII in the instructions that is not saved for this document is sent. Never put client data in instructions.
- **Code can go around it.** Calling `GeminiBackend` directly sends raw text. A test makes sure only that file imports Google's library, but nothing stops our own code from importing the backend.

**When it blocks a safe call**
- **Ordinary words or numbers that match a saved value:** "Price claims must be checked" is blocked if Helen Price is a client. "FINRA-2210" is blocked if an account ends in 2210.
- **A name found late:** if the first masking missed a name and a later raw section reveals it, sending the old masked text is blocked. This is safe, but the document must be masked again under a new id.

**Tokens**
- **Mask the whole document first.** If "Mr. Haddad" is sent first and "Omar Haddad" later, they get two different tokens.
- **Token-like text that first appears in a later raw section is treated as ours.** We cannot tell a typed "[CLIENT_1]" from an issued one.
- **Tokens are per document.** The same client can be [CLIENT_2] in one document and [CLIENT_1] in another.
- **One server process only (by design, not tested).** The lock does not work across several processes.

**Calls**
- Each attempt has a 60-second timeout. Retries and caching are covered in `INSPECTION_LIMITATIONS.md`.
- Tests use a local server, so they do not prove that the real Gemini accepts our requests. It did accept them in the runs for [EVALUATION.md](EVALUATION.md) and `SECURITY_TESTS.md`, but the tests would not notice if that changed.

## What I would improve next

1. Show the officer the masked text before it is sent, so a person can catch missed names.
2. Encrypt the database.
3. Add passports, IBANs, routing numbers and partial SSNs.
4. Use a separate token for people who are not clients.
5. Measure leaks on a larger set of realistic documents.
