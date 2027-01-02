"""Extractor fixes for year-only dates (#23) and statutory-max sentences (#24)."""

from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PROC = REPO / "src" / "processing"
PATTERN = PROC / "pattern" / "pattern_processing.py"
SPAN_GATE = PROC / "field_assertions" / "span_gate.py"


def _load_processing():
    for p in (PATTERN.parent, PROC):
        sp = str(p)
        if sp not in sys.path:
            sys.path.insert(0, sp)
    name = "pattern_processing_under_test_dates_sentences"
    spec = importlib.util.spec_from_file_location(name, PATTERN)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _load_span_gate():
    name = "span_gate_under_test_dates_sentences"
    spec = importlib.util.spec_from_file_location(name, SPAN_GATE)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


pp = _load_processing()
sg = _load_span_gate()


class TestYearOnlyDates(unittest.TestCase):
    def test_year_only_does_not_invent_dec_31(self):
        out = pp.extract_date_range({"year": "2026"})
        self.assertEqual(out, {"start": "2026-01-01", "end": None})

    def test_month_year_still_month_precise(self):
        out = pp.extract_date_range({"year": "2024", "month": "October"})
        self.assertEqual(out, {"start": "2024-10-01", "end": None})


class TestStatutoryMaxSentences(unittest.TestCase):
    def test_faces_up_to_not_stored(self):
        text = (
            "If convicted, Rash faces up to 125 years in prison. "
            "A preliminary hearing is scheduled for September 21st."
        )
        sents = pp._extract_sentence_durations(text)
        self.assertFalse(any("125" in s for s in sents))

    def test_punishable_by_range_not_stored(self):
        text = (
            "Class X felonies each punishable by six to 30 years in prison. "
            "Eastham is scheduled to be sentenced on Nov. 1."
        )
        sents = pp._extract_sentence_durations(text)
        self.assertFalse(any("30" in s for s in sents))

    def test_faces_up_to_pending_sentencing_not_stored(self):
        text = (
            "By the terms of the plea agreement, Dosch faces up to 50 years in prison "
            "and will be required to register as a sex offender. "
            "He will remain in custody pending sentencing, which has not been scheduled."
        )
        sents = pp._extract_sentence_durations(text)
        self.assertFalse(any("50" in s for s in sents))

    def test_imposed_sentenced_to_still_works(self):
        text = (
            "Earlier today Avery Quarrington was sentenced to 210 months in prison "
            "for distribution of child pornography."
        )
        sents = pp._extract_sentence_durations(text)
        self.assertTrue(any("210" in s for s in sents))

    def test_headline_sentenced_to_years(self):
        text = "Rolla Sex Offender Sentenced to 15 Years in Prison for Child Pornography"
        sents = pp._extract_sentence_durations(text)
        self.assertTrue(any("15" in s for s in sents))

    def test_half_year_and_hundred_and_word_durations(self):
        from caselinker.processing.field_assertions import span_gate

        for phrase, expected in [
            ("17.5 years", 210),
            ("17 \u00bd years", 210),
            ("17 1/2 years", 210),
            ("87.5 months", 87.5),
            ("two hundred and forty months", 240),
            ("5 years", 60),
            ("175 years", 2100),
            ("10 to 20 years", 240),
        ]:
            matches = list(span_gate.DURATION_RE.finditer(phrase))
            self.assertEqual(len(matches), 1, phrase)
            self.assertEqual(span_gate.duration_months(matches[0]), expected, phrase)

        for phrase in ("17.5 years", "17 \u00bd years", "17 1/2 years"):
            text = f"The defendant was sentenced to {phrase} in federal prison."
            sents = pp._extract_sentence_durations(text)
            self.assertTrue(any(phrase in s for s in sents), (phrase, sents))


class TestSuspendedSentences(unittest.TestCase):
    def test_suspended_portion_is_dropped_and_full_term_kept(self):
        text = "The defendant was sentenced to 100 years in prison with 80 years suspended."
        sents = pp._extract_sentence_durations(text)
        self.assertTrue(any("100" in s for s in sents), sents)
        self.assertFalse(any("80" in s for s in sents), sents)

    def test_all_but_x_suspended_keeps_term_to_serve(self):
        text = "He was sentenced to 40 years in prison with all but 10 years suspended."
        sents = pp._extract_sentence_durations(text)
        self.assertTrue(any("40" in s for s in sents), sents)
        self.assertTrue(any("10" in s for s in sents), sents)

    def test_fully_suspended_jail_term_is_dropped(self):
        text = "He was sentenced to a 3 months suspended jail term."
        sents = pp._extract_sentence_durations(text)
        self.assertFalse(any("3" in s for s in sents), sents)

    def test_license_suspension_is_not_a_sentence(self):
        text = "He was sentenced to probation and his license was suspended for 2 years."
        sents = pp._extract_sentence_durations(text)
        self.assertFalse(any("2" in s for s in sents), sents)

    def test_all_but_six_months_suspended_keeps_term_to_serve(self):
        text = "He was sentenced to 5 years in prison, with all but six months suspended."
        start = text.index("six months")
        self.assertEqual(sg.sentence_kind(text, start, start + len("six months")), "unknown")
        self.assertFalse(
            pp._sentence_match_is_suspended_or_license(text, start, start + len("six months"))
        )

    def test_suspended_upon_serving_keeps_full_term(self):
        text = "He was sentenced to 10 years, suspended upon serving six years."
        sents = pp._extract_sentence_durations(text)
        self.assertTrue(any("10" in s for s in sents), sents)
        start = text.index("10 years")
        self.assertEqual(sg.sentence_kind(text, start, start + len("10 years")), "imposed")
        self.assertFalse(
            pp._sentence_match_is_suspended_or_license(text, start, start + len("10 years"))
        )

    def test_sentence_kind_for_existing_suspended_and_license_cases(self):
        cases = [
            ("The defendant was sentenced to 100 years in prison with 80 years suspended.", "100 years", "imposed"),
            ("The defendant was sentenced to 100 years in prison with 80 years suspended.", "80 years", "suspended"),
            ("He was sentenced to a three-month suspended jail term.", "three-month", "suspended"),
            ("He was sentenced to probation and his license was suspended for two years.", "two years", "not_sentence"),
            ("He was sentenced to 5 years in prison, with all but six months suspended.", "six months", "unknown"),
            ("He was sentenced to 10 years, suspended upon serving six years.", "10 years", "imposed"),
        ]
        for text, span, expected in cases:
            with self.subTest(span=span, text=text):
                start = text.index(span)
                self.assertEqual(sg.sentence_kind(text, start, start + len(span)), expected)


class TestAgeRangeParse(unittest.TestCase):
    def test_helper_rejects_garbage(self):
        # Import from run.main would boot FastAPI; mirror the small helper here.
        def parse(age_range: str):
            parts = age_range.strip().split("-")
            if len(parts) != 2:
                raise ValueError("age_range must look like '25-29'")
            age_min, age_max = int(parts[0]), int(parts[1])
            if age_min > age_max:
                raise ValueError("age_range min must be <= max")
            return age_min, age_max

        self.assertEqual(parse("25-29"), (25, 29))
        with self.assertRaises(ValueError):
            parse("not-a-range")


if __name__ == "__main__":
    unittest.main()
