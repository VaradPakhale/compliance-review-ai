"""Splitting masked text into sections."""

import pytest

from app.inspection.sections import split_sections


def test_short_paragraphs_are_grouped_up_to_the_limit():
    text = "aaaa\n\nbbbb\n\ncccc"
    # "aaaa\n\nbbbb" is exactly 10 characters.
    assert [s.text for s in split_sections(text, 10)] == ["aaaa\n\nbbbb", "cccc"]
    assert [s.text for s in split_sections(text, 9)] == ["aaaa", "bbbb", "cccc"]


def test_a_long_paragraph_is_never_cut():
    text = "one\n\n" + "x" * 50 + "\n\ntwo"
    assert [s.text for s in split_sections(text, 10)] == ["one", "x" * 50, "two"]


@pytest.mark.parametrize(
    "text",
    [
        "One.\n\nTwo.\n\n\n\nThree.\n",
        "\n\n  One.\r\n\r\nTwo.\n \t\n  Three.",
        "Line one\nline two\n\nNext.",
    ],
)
def test_sections_are_exact_slices_and_lose_only_blank_space(text):
    for limit in (1, 12, 1200):
        sections = split_sections(text, limit)
        for s in sections:
            assert s.text == text[s.start : s.end]
        assert "".join("".join(s.text for s in sections).split()) == "".join(text.split())


def test_blank_text_has_no_sections():
    assert split_sections(" \n\n \n") == []
