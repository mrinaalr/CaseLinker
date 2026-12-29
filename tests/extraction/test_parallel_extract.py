"""Extracting in several processes gives the same cases as extracting in one (#208)."""

import os

import pandas as pd
import pytest

import caselinker.parallel as parallel
import caselinker.processing.processing as processing

CITIES = ["Columbus", "Dayton", "Toledo", "Akron"]


class FakeNER:
    """Finds the city of each case, so a result given to the wrong case would show."""

    backend = active_backend = "stanza"
    _stanza_use_bulk, _stanza_batch_size = True, 8

    class stanza_pipeline:
        model = "fake"

    def is_available(self):
        return True

    def extract_entities_bulk(self, texts, on_progress=None, cache=None):
        on_progress(len(texts))
        return [{"locations": [city for city in CITIES if city in text], "dates": [], "ages": [], "organizations": []}
                for text in texts]


@pytest.fixture(scope="module")
def frame():
    def text(n):
        return (f"A {20 + n}-year-old {CITIES[n % 4]} man was arrested and charged with possession of child "
                f"sexual abuse material. Detectives seized {n + 1} devices.")

    return pd.DataFrame([
        {"extracted_text": text(n), "source": f"TEST{n:02d}", "source_file": f"{n}.pdf"} for n in range(40)
    ])


def extract(frame, workers):
    cases = processing.process_cases(frame, workers=workers)
    for case in cases:
        del case["created_at"], case["updated_at"]
    return cases


def test_two_workers_return_the_same_cases_in_the_same_order(frame, monkeypatch, tmp_path):
    monkeypatch.setenv("CASELINKER_STANZA_CACHE", str(tmp_path / "saved.db"))
    monkeypatch.setattr(processing, "create_primary_ner_extractor", FakeNER)
    monkeypatch.setattr(processing.SemanticConcepts, "is_available", lambda self: False)
    one = extract(frame, workers=1)
    assert len(one) == 40
    assert [case["perpetrator_age"] for case in one] == [[age] for age in range(20, 60)]
    assert [case["ml_features"]["ner_entities"]["locations"] for case in one] == [[city] for city in CITIES * 10]

    used = []
    in_order = parallel.map_in_order
    monkeypatch.setattr(parallel, "map_in_order", lambda f, items, workers, **k: used.append((workers, k["keep"])) or in_order(f, items, workers, **k))
    assert extract(frame, workers=2) == one
    assert used == [(2, True)]


def test_the_workers_stay_for_the_next_pdf_but_not_after_a_failure():
    def worker():
        return list(parallel.map_in_order(eval, ["__import__('os').getpid()"], 1, keep=True))

    first = worker()
    assert first != [os.getpid()]
    assert worker() == first
    with pytest.raises(ZeroDivisionError):
        list(parallel.map_in_order(eval, ["1 / 0"], 1, keep=True))
    assert worker() != first


@pytest.mark.parametrize("cores, gigabytes, expected", [(10, 16, 8), (10, 8, 4), (4, 64, 3), (1, 4, 1)])
def test_the_number_of_workers_follows_the_cores_and_the_memory(monkeypatch, cores, gigabytes, expected):
    monkeypatch.delattr(os, "sched_getaffinity", raising=False)
    monkeypatch.setattr(os, "cpu_count", lambda: cores)
    monkeypatch.setattr(os, "sysconf", {"SC_PAGE_SIZE": 2**14, "SC_PHYS_PAGES": gigabytes * 2**16}.get, raising=False)
    monkeypatch.delenv("INGEST_WORKERS", raising=False)
    assert parallel.default_workers() == parallel.ingest_workers() == expected
    monkeypatch.setenv("INGEST_WORKERS", "2")
    assert parallel.ingest_workers() == 2
