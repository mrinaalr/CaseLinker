"""The same case gives its lists in the same order in every process (#199)."""

import json
import os
import subprocess
import sys

import pytest

SCRIPT = """
import json
from caselinker.processing.ml.ner_extraction import NERExtractor
from caselinker.processing.pattern import pattern_processing as pattern

case = {"case_text": (
    "He was charged with possession, distribution and production of child sexual abuse material. "
    "Investigators stated the videos showed the rape of an infant and of very young children. "
    "A detective told the court he was dangerous and would continue."
)}
agencies = ["FBI", "Dayton Police Department", "Ohio Attorney General"]
ner = NERExtractor.__new__(NERExtractor)  # skip __init__, so no model download
ner._is_available = lambda: True
ner.extract_entities = lambda text: {"organizations": agencies}
print(json.dumps({
    "topics": pattern.extract_topics(case),
    "severity": pattern.extract_severity(case),
    "phrases": pattern.extract_severity_phrases(case),
    "merged": ner.merge_with_pattern_results({"agencies_involved": ["HSI"]}, {"organizations": agencies})["agencies_involved"],
    "enhanced": ner.enhance_case_with_entities({**case, "agencies_involved": ["HSI"]})["agencies_involved"],
}))
"""


@pytest.fixture(scope="module")
def runs():
    found = []
    for seed in ("1", "2"):
        env = {**os.environ, "PYTHONHASHSEED": seed, "DATABASE_URL": ""}
        done = subprocess.run([sys.executable, "-c", SCRIPT], env=env, capture_output=True, text=True, check=True)
        found.append(json.loads(done.stdout.splitlines()[-1]))
    return found


@pytest.mark.parametrize("name", ["topics", "severity", "phrases", "merged", "enhanced"])
def test_two_processes_give_the_same_order(runs, name):
    first, second = runs[0][name], runs[1][name]
    assert len(first) >= 3
    assert first == second
