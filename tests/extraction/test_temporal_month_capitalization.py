"""Verify date recognition using fictional dates and sentences."""

import unittest

from caselinker.processing.pattern.temporal_tags import date_mentions


class TestTemporalMonthCapitalization(unittest.TestCase):
    def test_explicit_dates_with_different_month_capitalization(self):
        for date in ("OCT 02, 2025", "Oct. 2, 2025", "OCTOBER 2, 2025"):
            with self.subTest(date=date):
                text = f"An appointment was arranged for {date}."
                [mention] = date_mentions(text)
                self.assertEqual(mention["value"], "2025-10-02")
                self.assertEqual(text[mention["start"]:mention["end"]], date)

    def test_modal_verb_is_not_a_date(self):
        self.assertEqual(date_mentions("He may 5 times."), [])
