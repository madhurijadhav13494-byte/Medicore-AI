"""Unit tests for ticket subject slugification helper."""

from app.utils_slug import slugify_subject


def test_slugify_subject_basic() -> None:
    assert slugify_subject("Annual Check-up!") == "annual-check-up"


def test_slugify_subject_whitespace_and_punctuation() -> None:
    assert slugify_subject("  Follow-up: Lab Results (2026)  ") == "follow-up-lab-results-2026"


def test_slugify_subject_empty() -> None:
    assert slugify_subject("") == ""
