"""Agency authority grounding (FBI CDE + federal table)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
REG = ROOT / "data" / "agency_registry"
PROC = ROOT / "src" / "processing" / "agency_grounding.py"


def _load():
    spec = importlib.util.spec_from_file_location("agency_grounding", PROC)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader
    sys.modules["agency_grounding"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def ag():
    if not (REG / "MANIFEST.json").is_file():
        pytest.skip("agency registry not pinned (run scripts/run/fetch_agency_registry.sh)")
    return _load()


def test_missing_registry_raises(tmp_path, monkeypatch):
    mod = _load()
    empty = tmp_path / "empty_reg"
    empty.mkdir()
    monkeypatch.setenv("CASELINKER_AGENCY_REGISTRY_DIR", str(empty))
    with pytest.raises(mod.AgencyRegistryError):
        mod.require_agency_registry(empty)


def test_normalize_pd_expansion(ag):
    assert "Police Department" in ag.normalize_agency_name("Toms River PD")


def test_federal_fbi_grounds(ag):
    rows = ag.ground_case_agencies(["FBI"], source="NJ AG", case_id="t1")
    assert rows[0]["status"] == "grounded"
    assert rows[0]["code"] == "FBI"
    assert rows[0]["slug"] == "fbi"


def test_toms_river_pd_nj(ag):
    rows = ag.ground_case_agencies(
        ["Toms River PD"], source="NJ AG", case_id="t2"
    )
    assert rows[0]["status"] == "grounded", rows[0]
    assert rows[0]["ori"] == "NJ0150700"  # Toms River Township PD (Ocean County)
    assert rows[0]["agency_name"] == "Toms River Township Police Department"
    assert (rows[0].get("county") or "").upper() == "OCEAN"
    assert rows[0]["state_hint"] == "NJ"


def test_south_toms_river_never_collides_with_township(ag):
    rows = ag.ground_case_agencies(
        ["South Toms River Police Department"], source="NJ AG", case_id="t3"
    )
    assert rows[0]["status"] == "grounded", rows[0]
    assert rows[0]["ori"] == "NJ0152900"
    assert rows[0]["ori"] != "NJ0150700"


def test_international_out_of_scope_not_ungrounded(ag):
    for label in ("NCA", "Europol", "AFP", "Police Scotland", "Brazil Federal Police"):
        rows = ag.ground_case_agencies([label], source="NCMEC", case_id="intl")
        assert rows[0]["status"] == "out_of_scope", (label, rows[0])
        assert rows[0]["reason"] == "international_agency"


def test_generic_sheriff_ambiguous_without_county(ag):
    rows = ag.ground_case_agencies(
        ["Sheriff's Department"], source="NJ AG", case_id="gen"
    )
    assert rows[0]["status"] == "ambiguous"
    assert rows[0]["reason"] == "generic_no_place"


def test_prosecutor_is_out_of_registry_not_ungrounded(ag):
    rows = ag.ground_case_agencies(
        ["Ocean County Prosecutor's Office"], source="NJ AG", case_id="pros"
    )
    assert rows[0]["status"] == "out_of_registry"
    assert rows[0]["reason"] == "not_in_cde_registry"


def test_soft_prefix_no_longer_maps_jersey_state_to_jersey_city(ag):
    rows = ag.ground_case_agencies(
        ["Jersey State Police Department"], source="NJ AG", case_id="badsoft"
    )
    assert rows[0].get("ori") != "NJ0090600"
    assert rows[0]["status"] in {"ungrounded", "ambiguous", "out_of_registry"}


def test_mapper_mints_readable_agency_iri():
    sys.path.insert(0, str(ROOT / "ontology" / "pipeline"))
    from caselinker.graphs.features_to_cac import BASE, CaseToCAC, GRAPH_DETERMINISTIC
    from rdflib.namespace import DCTERMS, RDFS

    mapper = CaseToCAC()
    case = {
        "id": "agency_map_001",
        "source": "NJ AG",
        "agencies_involved": ["Toms River Police Department"],
        "agency_grounds": [
            {
                "mention": "Toms River Police Department",
                "status": "grounded",
                "ori": "NJ0152100",
                "agency_name": "Toms River Police Department",
                "state_hint": "NJ",
                "hint_source": "source",
                "slug": "toms-river-police-department-nj",
                "registry_version": "cde-2026-10-20",
            }
        ],
        "locations": [],
        "location_grounds": [],
        "case_topics": [],
        "platforms_used": [],
        "severity_indicators": [],
    }
    g, _ = mapper.map_case(case)
    uri = BASE["agency/toms-river-police-department-nj"]
    det = g.get_context(GRAPH_DETERMINISTIC)
    assert {str(o) for o in det.objects(uri, DCTERMS.identifier)} == {"ori:NJ0152100"}
    # How it was grounded lives in the provenance graph, not on the shared node (#57).
    assert not any("/vocab/" in str(p) for _, p, _ in det)
    assert "Toms River Police Department" in {str(x) for x in det.objects(uri, RDFS.label)}


# --- labels that are not grounded: how far one node is shared ----------------

def _agency_iris(case_id, source, mention, ground):
    sys.path.insert(0, str(ROOT / "ontology" / "pipeline"))
    from caselinker.graphs.features_to_cac import CAC_MULTI, CaseToCAC, GRAPH_DETERMINISTIC

    case = {
        "id": case_id, "source": source, "agencies_involved": [mention],
        "agency_grounds": [dict(ground, mention=mention, registry_version="cde-2026-10-20")],
        "locations": [], "location_grounds": [], "case_topics": [], "platforms_used": [], "severity_indicators": [],
    }
    g, _ = CaseToCAC().map_case(case)
    return {str(o) for o in g.get_context(GRAPH_DETERMINISTIC).objects(None, CAC_MULTI.involvesAgency)}


RES = "https://w3id.org/caselinker/resource/"
UNGROUNDED = {"status": "ungrounded", "reason": "no_cde_match"}


def test_springfield_in_two_states_is_two_nodes():
    # nj_ag_2017_001 (NJ release) and doj_ceos_2012_007 (federal release, Springfield, Ill.)
    nj = _agency_iris("nj_case", "NJ AG", "Springfield Police Department", dict(UNGROUNDED, state_hint="NJ"))
    fed = _agency_iris("ceos_case", "DOJ CEOS", "Springfield Police Department",
                       {"status": "ungrounded", "reason": "no_state_hint", "state_hint": None})
    assert nj == {RES + "agency/springfield-police-department-nj-unverified"}
    assert fed == {RES + "case/ceos_case/agency/springfield-police-department"}


def test_generic_sheriffs_department_does_not_cross_states():
    ambiguous = {"status": "ambiguous", "reason": "generic_no_place"}
    nj = _agency_iris("nj_case", "NJ AG", "Sheriff's Department", dict(ambiguous, state_hint="NJ"))
    oh = _agency_iris("oh_case", "Ohio AG", "Sheriff's Department", dict(ambiguous, state_hint="OH"))
    assert nj == {RES + "agency/sheriffs-department-nj-unverified"}
    assert oh == {RES + "agency/sheriffs-department-oh-unverified"}


def test_state_named_and_national_labels_stay_one_node(ag):
    assert ag.ungrounded_agency_scope("Kentucky State Police Department", dict(UNGROUNDED, state_hint="NJ")) == "shared"
    assert ag.ungrounded_agency_scope("S.C. Attorney General's Office", dict(UNGROUNDED, state_hint="SC")) == "shared"
    assert ag.ungrounded_agency_scope("Department of Homeland Security", UNGROUNDED) == "shared"
    assert ag.ungrounded_agency_scope("NCA", {"status": "out_of_scope"}) == "shared"
    # A county that shares a state's name is not that state.
    assert ag.ungrounded_agency_scope("Washington County Sheriff's Office", UNGROUNDED) == "case"


# --- state police (#59) -------------------------------------------------------

@pytest.mark.parametrize(
    "mention, source, ori",
    [
        ("New York State Police", "NCMEC", "NY1010000"),  # one statewide CDE row
        ("Delaware State Police", "NCMEC", "DEDSP0000"),  # CDE "State Police: Headquarters"
        ("Kentucky State Police", "KY SP", "KYKSP0000"),
    ],
)
def test_state_police_grounds_to_the_state_row(ag, mention, source, ori):
    row = ag.ground_case_agencies([mention], source=source, case_id="sp")[0]
    assert row["status"] == "grounded", row
    assert row["reason"] == "cde_state_police"
    assert row["ori"] == ori
    assert row["agency_kind"] == "state"


def test_state_police_with_posts_only_grounds_statewide_without_ori(ag):
    for mention in ("New Jersey State Police", "New Jersey State Police Department", "N.J. State Police"):
        row = ag.ground_case_agencies([mention], source="NCMEC", case_id="sp")[0]
        assert row["status"] == "grounded", row
        assert row["reason"] == "state_police_statewide"
        assert row["ori"] is None
        assert row["agency_name"] == "New Jersey State Police"
        assert row["slug"] == "new-jersey-state-police-nj"


def test_bare_state_police_takes_the_source_state(ag):
    row = ag.ground_case_agencies(["State Police"], source="NJ AG", case_id="sp")[0]
    assert row["status"] == "grounded", row
    assert row["agency_name"] == "New Jersey State Police"


def test_state_police_is_not_grounded_where_cde_has_no_agency_by_that_name(ag):
    # Missouri's CDE state police is the State Highway Patrol; Washington's is the State Patrol.
    for mention in ("Missouri State Police", "Washington State Police"):
        row = ag.ground_case_agencies([mention], source="NCMEC", case_id="sp")[0]
        assert row["status"] == "ungrounded", row
        assert row["reason"] == "no_cde_state_police"


# --- county sheriff recovered from the NER span (#60) --------------------------

def test_county_sheriffs_from_an_nj_partner_list_ground(ag):
    rows = ag.ground_case_agencies(
        ["Camden County Sheriff's Office", "Passaic County Sheriff's Department"], source="NJ AG", case_id="sh"
    )
    assert [(r["status"], r["ori"]) for r in rows] == [("grounded", "NJ0040000"), ("grounded", "NJ0160000")]


def test_secretary_of_state_police_does_not_ground_to_the_state_police(ag):
    row = ag.ground_case_agencies(["Secretary of State Police"], source="ILLINOIS AG", case_id="sos")[0]
    assert row.get("ori") != "ILISP0000" and row.get("agency_name") != "Illinois State Police", row


EDKY = "https://www.justice.gov/usao-edky/pr/made-up-release"


def _doj(ag, mention, url=EDKY, **kwargs):
    return ag.ground_case_agencies([mention], source="DOJ SAFE CHILDHOOD", source_url=url, case_id="doj", **kwargs)[0]


def test_the_district_in_the_link_places_a_local_agency(ag):
    row = _doj(ag, "Madison County Sheriff's Office")
    assert (row["status"], row["state_hint"], row["hint_source"]) == ("grounded", "KY", "usao"), row
    assert row["ori"].startswith("KY")
    assert _doj(ag, "State Police")["agency_name"] == "Kentucky State Police"


@pytest.mark.parametrize("mention", [
    "Cincinnati Police Department",  # Ohio, across the river
    "Sheriff's Department",
    "Madison County Commonwealth's Attorney",
])
def test_an_agency_the_district_does_not_have_stays_as_it_was(ag, mention):
    assert _doj(ag, mention) == _doj(ag, mention, url=None)
    assert _doj(ag, mention)["state_hint"] is None


@pytest.mark.parametrize("url", [None, "", "https://www.justice.gov/opa/pr/made-up-release"])
def test_a_link_without_a_district_changes_nothing(ag, url):
    row = _doj(ag, "Madison County Sheriff's Office", url=url)
    assert (row["status"], row["reason"]) == ("ungrounded", "no_state_hint")


def test_a_state_in_the_name_or_the_source_wins_over_the_district(ag):
    assert _doj(ag, "Indiana State Police")["state_hint"] == "IN"
    row = ag.ground_case_agencies(["Toms River PD"], source="NJ AG", source_url=EDKY, case_id="nj")[0]
    assert (row["ori"], row["hint_source"]) == ("NJ0150700", "source")


def test_a_county_the_release_puts_in_another_state_wins_over_the_district(ag):
    """Georgia and Florida both have a Walton County."""
    url = "https://www.justice.gov/usao-mdga/pr/made-up-release"
    place = {"mention": "Walton County", "status": "grounded", "entity_kind": "county"}
    florida, georgia, unstated = ([{**place, "state_hint": state}] for state in ("FL", "GA", None))
    assert _doj(ag, "Walton County Sheriff's Office", url=url, location_grounds=florida)["status"] == "ungrounded"
    assert _doj(ag, "Walton County Sheriff's Office", url=url, location_grounds=georgia)["state_hint"] == "GA"
    assert _doj(ag, "Walton County Sheriff's Office", url=url, location_grounds=unstated)["state_hint"] == "GA"


def test_ingest_and_graph_build_pass_the_link_along(ag):
    """A stored case without grounds is matched again when its graph is built."""
    from caselinker.graphs.features_to_cac import CaseToCAC
    from caselinker.processing.processing import MergeProcessing

    case = {"id": "doj", "source": "DOJ SAFE CHILDHOOD", "agencies_involved": ["Madison County Sheriff's Office"],
            "raw_data": {"source_url": EDKY}}
    merged = MergeProcessing()._apply_agency_grounds(dict(case))
    assert merged["agency_grounds"][0]["hint_source"] == "usao"
    again = CaseToCAC()._ground_agencies_for_case(case, case["agencies_involved"], [])
    assert again == merged["agency_grounds"]
