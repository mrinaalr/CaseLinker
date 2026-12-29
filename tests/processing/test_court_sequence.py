"""What a court case's filings put in order. Every case here is made up."""

import json

from caselinker.processing.court.sequence import offenses, stages


def fact(field, value, count=None, filing="indictment", page=1):
    return {"field": field, "value": value, "count_number": count, "filing_id": filing, "page": page, "snippet": "On that day Quillon Marden wrote to Minor Victim 1."}


CASE = {
    "filings": [
        {"filing_id": "complaint", "doc_type": "complaint", "filed": "2021-02-01"},
        {"filing_id": "indictment", "doc_type": "indictment", "filed": "2021-03-01"},
        {"filing_id": "judgment", "doc_type": "judgment", "filed": None},
    ],
    "facts": [
        fact("charge", {"offense": "older charge", "statute": "18 U.S.C. § 2252A"}, 1, "complaint"),
        fact("charge", {"offense": "enticement of a minor", "statute": "18 U.S.C. § 2422(b)"}, 1, page=2),
        fact("offense_date", {"start": "2020-01-05", "end": "2020-02"}, 1),
        fact("platform", {"name": "Discord"}, 1),
        fact("platform", {"name": "Snapchat"}),  # no count names it
        fact("victim_age", {"age": 13, "who": "child"}, 1),
        fact("charge", {"offense": "production of child sexual abuse material", "statute": "18 U.S.C. § 2251(a)"}, 2),
        fact("offense_date", {"start": "2020-03-01", "end": "2020-03-01"}, 2),
        fact("offense_date", {"start": "2020-05-01", "end": "2020-05-01"}, 2),
        fact("offense_date", {"start": "2020-06-01", "end": "2020-06-01"}, 3),  # a count whose offense was not read
    ],
}


def test_the_counts_of_the_last_charging_document():
    filing, (first, second) = offenses(CASE)
    assert filing == "indictment"
    assert first == {"count": 1, "offense": "enticement of a minor", "statute": "18 U.S.C. § 2422(b)", "page": 2, "start": "2020-01-05", "end": "2020-02", "platforms": ["Discord"]}
    assert (second["count"], second["start"], second["end"], second["platforms"]) == (2, None, None, [])  # two ranges are no one span


def test_nothing_about_a_person_is_in_the_order():
    said = json.dumps([offenses(CASE), stages(CASE)])
    assert not any(word in said for word in ("Marden", "Victim", "13", "wrote"))


def test_a_stage_without_a_date_still_follows():
    assert [(s["stage"], s["entered"], s["follows"]) for s in stages(CASE)] == [("charged", "2021-02-01", False), ("indicted", "2021-03-01", True), ("sentenced", None, True)]


def test_a_case_without_counts_has_no_order_of_offenses():
    assert offenses({"filings": CASE["filings"], "facts": [fact("charge", {"offense": "a", "statute": "b"})]}) == (None, [])
    assert stages({}) == []
