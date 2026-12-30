"""Regression tests for word-number charge counts and deduplication (#268)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PATTERN = ROOT / "src" / "processing" / "pattern"
for p in (ROOT / "src" / "processing", PATTERN):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

_spec = importlib.util.spec_from_file_location("pattern_processing", PATTERN / "pattern_processing.py")
proc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(proc)


def test_word_number_charge_count_is_extracted_without_duplicate():
    text = "The defendant was charged with five counts of sexual exploitation of a minor."
    charges = proc._extract_prosecution_charges(text)
    assert charges == [{"count": 5, "charge": "sexual exploitation of a minor"}]


def test_digit_charge_count_is_not_duplicated_with_count_one():
    text = "The defendant was charged with 5 counts of sexual exploitation of a minor."
    charges = proc._extract_prosecution_charges(text)
    assert charges == [{"count": 5, "charge": "sexual exploitation of a minor"}]


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        ("two", 2),
        ("three", 3),
        ("four", 4),
        ("five", 5),
        ("six", 6),
        ("seven", 7),
        ("eight", 8),
        ("nine", 9),
        ("ten", 10),
        ("eleven", 11),
        ("twelve", 12),
        ("thirteen", 13),
        ("fourteen", 14),
        ("fifteen", 15),
        ("sixteen", 16),
        ("seventeen", 17),
        ("eighteen", 18),
        ("nineteen", 19),
        ("twenty", 20),
    ],
)
def test_word_counts_two_through_twenty_are_extracted(word: str, expected: int):
    text = f"The defendant was indicted on {word} counts of possession of child pornography."
    charges = proc._extract_prosecution_charges(text)
    assert charges == [{"count": expected, "charge": "possession of child pornography"}]


def test_word_count_case_insensitive_and_parenthetical_digit():
    text = "He pleaded guilty to Seven (7) counts of distribution of child pornography."
    charges = proc._extract_prosecution_charges(text)
    assert charges == [{"count": 7, "charge": "distribution of child pornography"}]


def test_multiple_word_counted_charges_in_same_release():
    text = (
        "The defendant was charged with seven counts of possession of child pornography, "
        "and three counts of distribution of child pornography."
    )
    charges = proc._extract_prosecution_charges(text)
    assert charges == [
        {"count": 7, "charge": "possession of child pornography"},
        {"count": 3, "charge": "distribution of child pornography"},
    ]


def test_bare_charge_without_number_still_extracts_count_one():
    text = "The defendant was charged with sexual exploitation of a minor."
    charges = proc._extract_prosecution_charges(text)
    assert charges == [{"count": 1, "charge": "sexual exploitation of a minor"}]


def test_hyphenated_compound_number_is_not_truncated_to_trailing_word():
    text = "The defendant was indicted on twenty-five counts of possession of child pornography."
    charges = proc._extract_prosecution_charges(text)
    assert all(c["count"] != 5 for c in charges)
