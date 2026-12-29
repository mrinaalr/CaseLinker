"""What /lifecycle shows of the court cases. Every case here is made up."""

import pytest

from state_machines.trajectories.affordances import Registry
from state_machines.trajectories.court import build_payload

REGISTRY = Registry({"platforms": {"discord": {"name": "Discord", "capabilities": {
    "ephemerality": {"native": "yes", "confidence": "documented", "first_available": "2021-01-01"},
    "unmonitored_communication": {"native": "yes", "confidence": "documented", "first_available": "2015-05"},
    "anonymity": {"native": "yes", "confidence": "approximate", "first_available": "2015-05"},
    "generative_synthesis": {"native": "no"},
}}}})


def fact(field, value, count, page=1):
    return {"field": field, "value": value, "count_number": count, "filing_id": "indictment", "page": page}


def case(case_id, filed=("2020-06-01", "2021-01-01"), counts=()):
    facts = []
    for number, (offense, start, platform) in enumerate(counts, 1):
        facts.append(fact("charge", {"offense": offense, "statute": "18 U.S.C. § 2422(b)"}, number, number))
        facts += [fact("offense_date", {"start": start, "end": start}, number)] if start else []
        facts += [fact("platform", {"name": platform}, number)] if platform else []
    kinds = ("indictment", "judgment")
    return {"id": case_id, "linked_case_ids": ["press_1"], "facts": facts, "filings": [{"filing_id": k, "doc_type": k, "filed": f} for k, f in zip(kinds, filed)]}


def test_counts_alike_are_one_step_and_steps_stand_in_order_of_date():
    (row,) = build_payload([case("pacer_1", counts=[("b", None, None), ("a", "2020-03-01", "Discord"), ("a", "2020-01-01", None), ("a", "2020-03-01", "Discord")])], REGISTRY)["cases"]
    assert [(o["offense"], o["start"], o["counts"]) for o in row["offenses"]] == [("a", "2020-01-01", [3]), ("a", "2020-03-01", [2, 4]), ("b", None, [1])]
    assert row["charged_in"] == "indictment" and row["releases"] == ["press_1"]


@pytest.mark.parametrize("day, offered", [
    ("2020-03-01", {("anonymity", "uncertain"), ("unmonitored_communication", "supported")}),
    ("2022-03-01", {("anonymity", "uncertain"), ("unmonitored_communication", "supported"), ("ephemerality", "supported")}),
    (None, {("anonymity", "uncertain"), ("unmonitored_communication", "uncertain"), ("ephemerality", "uncertain")}),
])
def test_what_the_platform_offered_on_those_dates(day, offered):
    (row,) = build_payload([case("pacer_1", counts=[("a", day, "Discord")])], REGISTRY)["cases"]
    assert {(o["affordance"], o["availability"]) for o in row["offenses"][0]["offered"]} == offered


def test_the_page_says_csam():
    (row,) = build_payload([case("pacer_1", counts=[("possession of child pornography", None, None)])], REGISTRY)["cases"]
    assert row["offenses"][0]["offense"] == "possession of CSAM"


def test_the_summary_counts_cases_and_the_days_between_stages():
    cases = [case("pacer_1", ("2020-06-01", "2020-06-11")), case("pacer_2", ("2020-06-01", "2020-07-01")), case("pacer_3", ("2020-06-01", None)),
             case("pacer_4", ("2020-06-01", "2020-01-01")), {"id": "pacer_5", "linked_case_ids": [], "filings": [], "facts": []}]
    summary = build_payload(cases, REGISTRY)["summary"]
    assert summary["cases"] == 4 and summary["stages"] == {"charged": 0, "indicted": 4, "pleaded_guilty": 0, "sentenced": 4}
    assert summary["steps"] == [{"from": "indicted", "to": "sentenced", "cases": 3, "dated": 2, "median_days": 10}]  # pacer_4 runs against its dates
