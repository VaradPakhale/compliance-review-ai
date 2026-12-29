"""Token numbering, linking names to clients, and restoring text."""

import pytest

from app.masking.masker import mask_text, restore_text, unmask_text

TWELVE_NAMES = [
    "Alice Morgan", "Brian Foster", "Carol Jennings", "David Whitaker",
    "Emily Sanders", "Frank Donovan", "Grace Holloway", "Henry Caldwell",
    "Irene Maxwell", "James Thornton", "Karen Ellison", "Louis Bennett",
]  # fmt: skip


def test_full_name_surname_and_first_name_share_one_token():
    text = "Priya Raman called. Mr. Raman wrote. Priya's balance is $900."
    result = mask_text(text)
    assert result.masked_text == (
        "[CLIENT_1] called. Mr. [CLIENT_1] wrote. [CLIENT_1]'s balance is [AMOUNT_1]."
    )
    assert result.mapping["[CLIENT_1]"] == "Priya Raman"


def test_shared_surname_is_not_guessed():
    text = "Priya Raman and Tomas Raman signed. Mr. Raman called. Priya left."
    result = mask_text(text)
    assert result.masked_text == (
        "[CLIENT_1] and [CLIENT_2] signed. Mr. [CLIENT_3] called. [CLIENT_1] left."
    )
    assert result.mapping["[CLIENT_3]"] == "Raman"


def test_shared_first_name_is_not_guessed():
    text = "David Whitaker and David Caldwell signed. Then David called Mr. Whitaker."
    result = mask_text(text)
    assert result.masked_text == (
        "[CLIENT_1] and [CLIENT_2] signed. Then [CLIENT_3] called Mr. [CLIENT_1]."
    )


def test_known_name_is_masked_even_when_presidio_misses_it():
    text = "Will Mercer signed. will mercer left. Mr. Mercer called."
    result = mask_text(text, known_names=["WILL MERCER"])
    assert result.masked_text == "[CLIENT_1] signed. [CLIENT_1] left. Mr. [CLIENT_1] called."
    assert restore_text(result.masked_text, result.spans) == text


@pytest.mark.parametrize(
    "text, known, masked",
    [
        # Title and extra spaces in the officer's entry are ignored.
        ("Sri Wahyuni signed.", ["  Ms. Sri  Wahyuni "], "[CLIENT_1] signed."),
        # The officer's list beats the company rule.
        ("Sri Wahyuni LLC opened.", ["Sri Wahyuni"], "[CLIENT_1] LLC opened."),
        # An initial or a curly apostrophe in the document still matches.
        ("Will R. O’Dell signed.", ["Will O'Dell"], "[CLIENT_1] signed."),
        ("Nothing here.", ["", "  ", "Sri Wahyuni"], "Nothing here."),
        # The shared-surname rule also applies to known names.
        ("Mr. Voss called.", ["Nadia Voss", "Emil Voss"], "Mr. [CLIENT_1] called."),
    ],
)
def test_known_name_variations(text, known, masked):
    assert mask_text(text, known).masked_text == masked


@pytest.mark.parametrize(
    "text, masked",
    [
        ("Omar J. Haddad and Omar Haddad signed. Mr. Haddad left.",
         "[CLIENT_1] and [CLIENT_1] signed. Mr. [CLIENT_1] left."),
        ("Omar James Haddad and Omar J. Haddad signed.", "[CLIENT_1] and [CLIENT_1] signed."),
        # Which one is plain "Omar Haddad"? Unknown, so nobody is joined.
        ("Omar J. Haddad, Omar K. Haddad and Omar Haddad signed.",
         "[CLIENT_1], [CLIENT_2] and [CLIENT_3] signed."),
        # These may be father and son.
        ("Omar Haddad Sr. and Omar Haddad Jr. signed.", "[CLIENT_1] and [CLIENT_2] signed."),
    ],
)  # fmt: skip
def test_middle_names_are_joined_only_when_clear(text, masked):
    assert mask_text(text).masked_text == masked


def test_card_and_birth_date_tokens():
    text = "Nadia Voss, born 04/12/1961, paid with 4111 1111 1111 1111."
    result = mask_text(text)
    assert result.masked_text == "[CLIENT_1], born [DOB_1], paid with [CARD_1]."
    assert unmask_text(result.masked_text, result.mapping) == text


def test_same_phone_in_two_formats_shares_a_token():
    text = "Call (614) 555-0147 or 614-555-0147."
    result = mask_text(text)
    assert result.masked_text == "Call [PHONE_1] or [PHONE_1]."
    assert restore_text(result.masked_text, result.spans) == text


def test_more_than_ten_clients():
    text = "\n\n".join(f"{name} signed the form." for name in TWELVE_NAMES)
    result = mask_text(text)
    assert result.mapping == {f"[CLIENT_{i}]": n for i, n in enumerate(TWELVE_NAMES, start=1)}
    assert unmask_text(result.masked_text, result.mapping) == text


def test_client_1_does_not_corrupt_client_10():
    mapping = {"[CLIENT_1]": "Ann", "[CLIENT_10]": "Bob"}
    assert unmask_text("[CLIENT_10] met [CLIENT_1]", mapping) == "Bob met Ann"


def test_unmask_does_not_replace_inside_replaced_values():
    mapping = {"[CLIENT_1]": "[CLIENT_2]", "[CLIENT_2]": "Bob"}
    assert unmask_text("[CLIENT_1]", mapping) == "[CLIENT_2]"


def test_unknown_token_is_left_alone():
    assert unmask_text("[CLIENT_9] signed", {"[CLIENT_1]": "Ann"}) == "[CLIENT_9] signed"


@pytest.mark.parametrize(
    "text, masked",
    [
        ("Template [CLIENT_1]. Jane Roe signed.", "Template [CLIENT_1]. [CLIENT_2] signed."),
        ("Jane Roe signed. Template [CLIENT_1].", "[CLIENT_2] signed. Template [CLIENT_1]."),
    ],
)
def test_existing_token_text_is_kept_and_not_reused(text, masked):
    result = mask_text(text)
    assert result.masked_text == masked
    assert "[CLIENT_1]" not in result.mapping
    assert unmask_text(result.masked_text, result.mapping) == text
    assert restore_text(result.masked_text, result.spans) == text


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Nothing private here.",
        "  José Álvarez\r\n\tSSN: 912447086 \U0001f600 Mr. ÁLVAREZ's balance: $5,000\n\n",
        "Daniel [CLIENT_2] and Jane Roe[CLIENT_1] met.",
    ],
)
def test_restore_and_positions_are_exact(text):
    result = mask_text(text)
    assert restore_text(result.masked_text, result.spans) == text
    for s in result.spans:
        assert text[s.start : s.end] == s.original
        assert result.masked_text[s.masked_start : s.masked_end] == s.token


def test_repr_hides_raw_values():
    result = mask_text("Jane Roe has SSN: 912447086.")
    assert "Roe" not in repr(result) and "912447086" not in repr(result)
