"""AI-CSAM topic extraction: lexical only; no embedding-only promotion."""

from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PROC = REPO / "src" / "processing"
AI_PATTERNS = PROC / "pattern" / "ai_extraction_patterns.py"
MERGE = PROC / "merge_processing.py"


def _load(name: str, path: Path, extra_paths: list[Path] | None = None):
    for p in extra_paths or []:
        sp = str(p)
        if sp not in sys.path:
            sys.path.insert(0, sp)
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


ai = _load("ai_extraction_patterns_under_test", AI_PATTERNS, [AI_PATTERNS.parent])


class TestAiCsamLexical(unittest.TestCase):
    def test_artificially_generated_matches(self):
        self.assertTrue(
            ai.AI_CSAM_TOPIC_RE.search("Artificially-Generated Files of CSAM")
        )
        self.assertTrue(
            ai.AI_CSAM_TOPIC_RE.search(
                "possession of artificially generated child sexual abuse material"
            )
        )

    def test_true_genai_still_matches(self):
        self.assertTrue(
            ai.AI_CSAM_TOPIC_RE.search(
                "used artificial intelligence to create child sexual abuse material"
            )
        )
        self.assertTrue(ai.AI_CSAM_TOPIC_RE.search("possessing AI-generated images"))
        self.assertTrue(
            ai.AI_CSAM_TOPIC_RE.search(
                "images were created using artificial intelligence"
            )
        )

    def test_non_ai_wording_does_not_match(self):
        for text in (
            "computer-generated images of a minor were listed in the report",
            "digitally generated images of a minor were listed in the report",
            "the charge was obscene visual representations of a minor",
            "computer-generated or animated content showing children",
        ):
            self.assertIsNone(ai.AI_CSAM_TOPIC_RE.search(text), text)

    def test_ai_morphing_wording_matches(self):
        for text in (
            "he admitted using AI to morph ordinary photos",
            "she utilized AI to manipulate and merge their images",
            "the images were artificial intelligence (AI) morphed",
            "he produced the images through AI morphing",
            "he received artificial intelligence-morphed images",
            "using artificial intelligence (AI) to turn them into fake images",
        ):
            self.assertTrue(ai.AI_CSAM_TOPIC_RE.search(text), text)

    def test_super_intelligence_reads_like_ai(self):
        for text in (
            "convicted of offenses including SI-generated material",
            "images that had been generated using Super Intelligence (SI)",
            "he used a superintelligence program to create the images",
            "he used Super Intelligence (also known as SI) technology to modify the images",
        ):
            self.assertTrue(ai.AI_CSAM_TOPIC_RE.search(text), text)
        for text in ("he used Super Intelligence", "he used SI tools", "an SI chatbot"):
            self.assertTrue(ai.GEN_AI_TOOL_RE.search(text), text)

    def test_other_ways_to_say_ai_was_used_match(self):
        for text in (
            "he used an application to create “AI” images",
            "sentenced for possession of AI photos",
            "uploaded to an artificial intelligence (AI) image generator",
            "he had used AI and a software program to make the files",
            "AI-powered apps that he used to depict people",
        ):
            self.assertTrue(ai.AI_CSAM_TOPIC_RE.search(text), text)

    def test_news_and_law_about_super_intelligence_do_not_match(self):
        for text in (
            "the department launched a Super Intelligence Task Force",
            "the new law applies regardless of whether it was created by SI",
            "HSI agents used the images to identify him",
        ):
            self.assertIsNone(ai.AI_CSAM_TOPIC_RE.search(text), text)

    def test_law_sentence_does_not_match(self):
        self.assertIsNone(
            ai.AI_CSAM_TOPIC_RE.search(
                "the new law applies regardless of whether it was created by AI"
            )
        )

    def test_generic_ai_speech_does_not_match(self):
        speech = (
            "The advent of artificial intelligence has additionally made CSAM "
            "much easier to produce and obtain."
        )
        self.assertIsNone(ai.AI_CSAM_TOPIC_RE.search(speech))


class TestNoSemanticPromotion(unittest.TestCase):
    def test_merge_does_not_add_ai_csam_from_embedding(self):
        merge_mod = _load(
            "merge_processing_under_test",
            MERGE,
            [PROC, AI_PATTERNS.parent],
        )
        mp = merge_mod.MergeProcessing()
        merged = mp._merge_semantic_concepts(
            {
                "case_topics": ["possession", "csam"],
                "ml_features": {
                    "semantic_severity": {
                        "scores": {
                            "ai_and_internet_tools": 0.95,
                            "possession_csam": 0.2,
                        }
                    }
                },
            }
        )
        self.assertNotIn("ai_csam", merged.get("case_topics") or [])


if __name__ == "__main__":
    unittest.main()
