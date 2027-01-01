"""An agency is counted by its register number or its state, not by its name. All made up."""
from __future__ import annotations

from caselinker.processing.agency_count import BASES, count_agencies


def registered(ori, state):
    return {"status": "grounded", "hint_source": "source", "ori": ori, "agency_kind": "local", "state_hint": state}


def federal(code, kind="federal"):
    return {"status": "grounded", "hint_source": "federal", "code": code, "agency_kind": kind, "state_hint": None}


def no_state(reason="no_state_hint"):
    return {"status": "ungrounded", "reason": reason, "state_hint": None}


def in_state(state, reason="not_in_cde_registry", status="ungrounded"):
    return {"status": status, "reason": reason, "state_hint": state}


def agencies(*mentions):
    count = count_agencies(mentions)
    assert list(count["agencies_by"]) == list(BASES)
    assert sum(count["agencies_by"].values()) == count["agencies"]
    return count["agencies"]


def test_one_name_with_two_register_numbers_is_two_agencies():
    name = "Madison County Sheriff's Office"
    assert agencies((name, registered("IL0600000", "IL")), (name, registered("NY0260000", "NY"))) == 2


def test_two_wordings_with_one_register_number_are_one_agency():
    ground = registered("IL0600000", "IL")
    assert agencies(("Madison County Sheriff's Office", ground), ("Madison County Sheriff's Department", ground)) == 1


def test_a_name_without_a_state_counts_once_and_only_when_it_is_new():
    known = ("Fairview Police Department", registered("NJ0021800", "NJ"))
    assert agencies(known, ("Fairview Police Department", no_state())) == 1
    assert agencies(known, ("Lakeview Police Department", no_state()), ("Lakeview Police Department", None)) == 2


def test_a_prosecutor_is_told_apart_by_state():
    name = "Madison County District Attorney's Office"
    assert agencies((name, in_state("NY")), (name, in_state("TX")), (name, no_state())) == 2


def test_a_source_state_the_register_does_not_confirm_is_not_used():
    name = "Lakeview Police Department"
    assert agencies((name, in_state("SC", "no_cde_match")), (name, in_state("PA", "no_cde_match"))) == 1


def test_wordings_of_a_federal_or_state_body_are_one_agency():
    assert agencies(("FBI", federal("FBI")), ("ICE", federal("ICE")), ("Chicago ICE", no_state())) == 2
    assert agencies(("Pennsylvania Attorney General's Office", no_state()),
                    ("Pennsylvania Office of the Attorney General", no_state()),
                    ("Attorney General's Office of Special Prosecutions", in_state("PA")),
                    ("New Jersey Attorney General's Office", no_state())) == 2


def test_task_forces_and_units_are_counted_on_their_own():
    count = count_agencies([
        ("ICAC", federal("ICAC", "task_force")),
        ("North Texas Fugitive Task Force", no_state()),
        ("Madison County Sheriff's Office", registered("IL0600000", "IL")),
        ("Georgia Bureau of Investigation", no_state()),
    ])
    assert (count["agencies"], count["task_forces"]) == (2, 2)


def test_ncmec_and_empty_names_are_no_agency():
    assert agencies(("NCMEC", federal("NCMEC")), ("", None), ("Police Department", no_state())) == 0
