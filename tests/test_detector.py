"""Detector rules, using invented examples that are not in data/."""

import logging

import pytest

from app.masking.detector import Span, detect, merge_overlaps, surname


def found(text: str, kind: str) -> list[str]:
    return [text[s.start : s.end] for s in detect(text) if s.type == kind]


# --- SSN ---


def test_ssn_without_dashes_is_found_when_there_is_context():
    assert found("SSN: 912447086", "SSN") == ["912447086"]


def test_nine_digits_without_context_are_not_an_ssn():
    assert found("Shipment reference 912447086 arrived.", "SSN") == []


@pytest.mark.parametrize(
    "text",
    [
        "The office is in Austin, TX 78701-1234.",
        # "SSN" nearby boosts the ZIP code's score above the minimum.
        "SSN: 912-44-7086, ZIP 78701-1234",
    ],
)
def test_zip_plus_4_is_not_an_ssn(text):
    assert "78701-1234" not in found(text, "SSN")


# --- Accounts and addresses ---


@pytest.mark.parametrize(
    "text, account",
    [
        ("Refer to #QX-7741902 for details.", "#QX-7741902"),
        ("Her account number is 55512345.", "55512345"),
        ("Acct. no. 4410-2288 is open.", "4410-2288"),
    ],
)
def test_account_formats(text, account):
    assert found(text, "ACCOUNT") == [account]


def test_known_account_is_found_again_without_context():
    text = "Account number 55512345 is open. Quote 55512345 when you call."
    assert found(text, "ACCOUNT") == ["55512345", "55512345"]


@pytest.mark.parametrize(
    "address",
    [
        "1200 N. Main St., Apt 4B, Austin, TX 78701-1234",
        "9 Elm Road\nDover, Delaware 19901",
        "P.O. Box 12, Dover, DE 19901",
        "77 Oak Street",
    ],
)
def test_whole_address_is_one_span(address):
    assert found(f"Please write to {address} today.", "ADDRESS") == [address]


# --- People and companies ---


def test_later_surname_and_capitalised_name_are_found():
    text = "Tobias Lindqvist signed. Later LINDQVIST called, and Mr. Lindqvist's son wrote."
    assert found(text, "PERSON") == ["Tobias Lindqvist", "LINDQVIST", "Lindqvist"]


def test_surname_does_not_match_an_ordinary_word():
    text = "Helen Price signed. The price of the fund rose."
    assert found(text, "PERSON") == ["Helen Price"]


@pytest.mark.parametrize("company", ["Whitfield Barrow LLC", "Martin Ellery Advisors", "Ellery & Co"])
def test_company_is_not_a_person(company):
    text = f"Grace Whitfield met {company} on Monday."
    assert found(text, "PERSON") == ["Grace Whitfield"]


@pytest.mark.parametrize(
    "name, expected",
    [("Daniel Hayes Jr.", "Hayes"), ("Anna de la Cruz", "de la Cruz"), ("Okafor", "Okafor")],
)
def test_surname(name, expected):
    assert surname(name) == expected


# --- Amounts ---


@pytest.mark.parametrize(
    "text, amounts",
    [
        # A person in the same sentence.
        ("Grace Whitfield will add 50,000 dollars.", ["50,000 dollars"]),
        # A client word in the same clause.
        ("We received your payment of $310.25.", ["$310.25"]),
        # A finance word, with a person elsewhere in the document.
        ("Grace Whitfield called.\n\nThe balance is $5,000.", ["$5,000"]),
        ("Account number 55512345\n\nTotal holdings: $1.2 million", ["$1.2 million"]),
        # A full stop after a title does not cut the sentence short.
        ("The $9,000 was paid in by Mr. Whitfield.", ["$9,000"]),
    ],
)
def test_client_amounts_are_masked(text, amounts):
    assert found(text, "AMOUNT") == amounts


@pytest.mark.parametrize(
    "text",
    [
        "Grace Whitfield called.\n\nInvestors withdrew $4 billion from bond funds.",
        "Grace Whitfield called.\n\nEach trade costs $4.95.",
        "The minimum deposit is $500.",  # nobody is named in this document
    ],
)
def test_market_figures_and_prices_survive(text):
    assert found(text, "AMOUNT") == []


@pytest.mark.parametrize(
    "text, amounts",
    [
        # The clue word and the amount are separated by commas.
        ("Your balance, as of June, is $5,000.", ["$5,000"]),
        ("Nadia Voss called.\n\nThe deposit, made in May, was $620.", ["$620"]),
        # A market word next to the amount still protects it.
        ("Investors moved $3 billion into bonds, which may affect your account.", []),
    ],
)
def test_clue_words_work_across_commas(text, amounts):
    assert found(text, "AMOUNT") == amounts


# --- Business words after a client's name ---


@pytest.mark.parametrize(
    "text, person, amount",
    [
        ("Helen Price Capital gains were $400.", "Helen Price", "$400"),
        ("Nadia Voss Investments fell to $7,100.", "Nadia Voss", "$7,100"),
        ("The Lindqvist Family Trust holds $90,000.", "Lindqvist", "$90,000"),
        ("The Omar Haddad Revocable Trust holds $2,000.", "Omar Haddad", "$2,000"),
    ],
)
def test_client_name_before_a_business_word_is_masked(text, person, amount):
    assert found(text, "PERSON") == [person]
    assert found(text, "AMOUNT") == [amount]


def test_ordinary_trusts_are_not_people():
    assert detect("Sutter Real Estate Investment Trust rose.") == []


# --- Cards ---


@pytest.mark.parametrize(
    "card",
    ["4111 1111 1111 1111", "5555-5555-5555-4444", "2223003122003222", "3782 822463 10005"],
)
def test_card_numbers_are_found(card):
    assert found(f"Paid with {card} exp 04/27.", "CARD") == [card]


def test_number_that_fails_the_checksum_is_not_a_card():
    assert found("Order 4111 1111 1111 1112 shipped.", "CARD") == []


# --- Birth dates ---


@pytest.mark.parametrize(
    "text, date",
    [
        ("She was born on 12 April 1961.", "12 April 1961"),
        ("Born in Dover on April 12, 1961.", "April 12, 1961"),
        ("Date of birth: 04/12/1961", "04/12/1961"),
        ("DOB 1961-04-12", "1961-04-12"),
        ("04/12/1961 (date of birth)", "04/12/1961"),
    ],
)
def test_birth_dates_are_found(text, date):
    assert found(text, "DOB") == [date]


@pytest.mark.parametrize(
    "text",
    [
        "Signed on 3 May 2026.",
        "The office opened on April 2, 2009.",
        "Born in Ohio, she signed on 3 May 2026.",
    ],
)
def test_ordinary_dates_survive(text):
    assert found(text, "DOB") == []


# --- Overlaps ---


def test_address_beats_the_name_inside_it():
    text = "Ivan Mercer lives at 18 Mercer Avenue, Dover, DE 19901."
    assert found(text, "ADDRESS") == ["18 Mercer Avenue, Dover, DE 19901"]
    assert found(text, "PERSON") == ["Ivan Mercer"]


def test_email_beats_the_name_inside_it():
    text = "Ivan Mercer uses Ivan.Mercer@example.com now."
    assert found(text, "EMAIL") == ["Ivan.Mercer@example.com"]
    assert found(text, "PERSON") == ["Ivan Mercer"]


def test_partial_overlap_is_joined_so_nothing_leaks():
    spans = [Span(0, 10, "PERSON"), Span(5, 20, "ADDRESS"), Span(20, 25, "PHONE")]
    assert merge_overlaps(spans) == [Span(0, 20, "ADDRESS"), Span(20, 25, "PHONE")]


# --- Logging ---


def test_document_text_is_never_logged(caplog):
    with caplog.at_level(logging.DEBUG):
        detect("Ivan Mercer has SSN: 912447086 and account number 55512345.")
    for secret in ("Ivan", "Mercer", "912447086", "55512345"):
        assert secret.lower() not in caplog.text.lower()
