"""Utilities for generating URL-safe slugs."""

from slugify import slugify


def slugify_subject(subject: str) -> str:
    """Return the lowercase URL slug for a ticket subject."""
    return slugify(subject)
