from caselinker.processing.agency_label_normalize import distinct_named_agencies


def test_distinct_named_agencies_list_with_repeats_and_uniques_give_same_answer():
    labels_unique = ["Boston Police Department", "FBI", "HSI"]
    labels_repeats = labels_unique * 20000

    assert distinct_named_agencies(labels_unique) == distinct_named_agencies(labels_repeats)