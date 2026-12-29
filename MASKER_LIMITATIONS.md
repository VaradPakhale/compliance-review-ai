# Masker limitations

Every limit below was confirmed by running the code on invented text.

## What can leak

| What | Example that stays visible | Why |
|---|---|---|
| Names Presidio misses | "Will Grace signed." | The language model does not see a name. Entering client names at upload (`known_names`) fixes this. |
| First name alone | "Will called." even if "Will Mercer" was entered | Many first names are ordinary words, so we rely on Presidio for these. |
| Company named after a client | "Helen Price LLC", "Price Advisors" | Company names are kept on purpose. `known_names` masks the full name, but not a surname used alone in a company name. |
| Amounts with no clue nearby | "That comes to $7,250." | No client, client word or finance word in the sentence. |
| Client amounts beside a market word | "Investors hold $5,000, your balance." | The market word protects the figure. |
| Amounts without a currency sign | "Portfolio value: 125,000", "five thousand dollars" | We only look for digits with a currency sign or word. |
| Unusual addresses | "42 Birchwood, Dover", UK postcodes | The rules expect US addresses with a street type or a ZIP code. |
| Some birth dates | "born in 1961", "born in Dover, Delaware on April 12, 1961" | We need a full date, with no comma between the birth word and the date. |
| Numbers without context | "Reference 912447086", "SSN ending in 7086", "555-0147" | They look like any other number. |
| Types we do not look for | Passport numbers, IBANs | Not built. |

## What is masked or labelled wrongly

When unsure we mask, because a leak is worse than a missing detail.

- **Market figures in a sentence that names a client:** "Helen Price asked about the $12 billion bond market."
- **General amounts next to a clue word:** "The minimum deposit is $500", if the document names a client.
- **Companies ending in an everyday word:** "Martin Ellery Capital" becomes "[CLIENT_1] Capital", because "Helen Price Capital gains" looks the same.
- **Ordinary words that match a surname and start with a capital:** "Price is what you pay", if Helen Price is a client.
- **Codes that look like accounts:** "ISO-27001" becomes an account.
- **Wrong label:** a bank routing number became a phone, and part of a UK address became a client.
- **Long numbers that pass the card checksum by chance** become cards.
- **Everyone is a CLIENT**, including advisers and officials.
- **One person can get two tokens:** "Ms. de la Cruz" is not linked to "Anna de la Cruz". Plain "Daniel Hayes" is kept separate if both "Daniel J." and "Daniel K. Hayes" appear.

## Storage and display

- **The database is not encrypted.** It holds raw PII, protected only by file permissions (owner-only).
- **`unmask_text()` can change the wording.** "Mr. Hayes" comes back as "Mr. Daniel Hayes". Use the saved spans for exact text and highlights.

## What I would improve next

1. Show the officer the masked text before it is sent, so a person can catch missed names.
2. Encrypt the database.
3. Add passports, IBANs, routing numbers and partial SSNs.
4. Use a separate token for people who are not clients.
5. Measure leaks on a larger set of realistic documents.
