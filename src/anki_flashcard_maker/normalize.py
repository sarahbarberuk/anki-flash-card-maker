"""Text normalization shared by tokenizing and dictionary lookup."""

from __future__ import annotations

_STRESS_MARKS = str.maketrans("", "", "\u0301\u0300")


def strip_stress(text: str) -> str:
    """Remove combining acute and grave stress marks (за́мок → замок)."""
    return text.translate(_STRESS_MARKS)


def lookup_key(word: str) -> str:
    """Key for matching words regardless of case, stress marks, or ё/е spelling."""
    return strip_stress(word).lower().replace("ё", "е")
