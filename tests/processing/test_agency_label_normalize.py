from unittest.mock import patch
from caselinker.processing.agency_label_normalize import distinct_named_agencies, normalize_agency_label_for_ingest


def test_distinct_named_agencies_list_with_repeats_and_uniques_give_same_answer():
    labels_unique = ["Boston Police Department", "FBI", "HSI"]
    labels_repeats = labels_unique * 20000

    assert distinct_named_agencies(labels_unique) == distinct_named_agencies(labels_repeats)


def test_distinct_named_agencies_calls_normalize_agency_label_for_ingest_once_per_unique_label():
    labels_unique = ["Boston Police Department", "FBI", "HSI"]
    labels_repeats = labels_unique * 20000

    with patch(
            "caselinker.processing.agency_label_normalize.normalize_agency_label_for_ingest") as ingest_mock:
        distinct_named_agencies(labels_repeats)
    assert ingest_mock.call_count == len(labels_unique)
