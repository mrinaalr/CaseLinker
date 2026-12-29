"""Location authority grounding (post-extract linker, not a witness)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GAZ = ROOT / "data" / "gazetteer"
PROC = ROOT / "src" / "processing" / "location_grounding.py"


def _load_mod():
    spec = importlib.util.spec_from_file_location("location_grounding", PROC)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader
    sys.modules["location_grounding"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def lg():
    if not (GAZ / "2024_Gaz_counties_national.txt").is_file():
        pytest.skip("Census gazetteer not present (run scripts/run/fetch_gazetteer.sh)")
    return _load_mod()


def test_cumberland_county_nj_grounds_to_fips(lg):
    rows = lg.ground_case_locations(
        ["Cumberland County"],
        source="NJ AG",
        case_text="The New Jersey Attorney General announced arrests in Cumberland County.",
        case_id="nj_ag_test_001",
    )
    assert len(rows) == 1
    assert rows[0]["status"] == "grounded"
    assert rows[0]["fips"] == "34011"
    assert rows[0]["entity_kind"] == "county"


def test_wva_accent_and_alert_ice():
    lg = _load_mod()
    assert lg.resolve_abbrev_token("W.va.") == "WV"
    assert lg._norm("San José") == "san jose"
    assert lg.strip_possessive("Mary\u2019s") == "Mary"
    assert lg.is_international_source("ALERT ICE")
    assert "ALERT ICE" not in lg.FEDERAL_SOURCES


def test_sc_abbrev_grounds_as_state(lg):
    # Pure state abbrev must ground even when the "string" hint source is demoted.
    rows = lg.ground_case_locations(["S.C."], source="SCAG ICAC", case_text="")
    assert rows[0]["status"] == "grounded", rows[0]
    assert rows[0]["entity_kind"] == "state"
    assert rows[0]["fips"] == "45"
    assert rows[0].get("slug") in {None, "south-carolina-sc", "south-carolina"} or (
        "south-carolina" in (rows[0].get("slug") or "")
    )


def test_possessive_stripped(lg):
    rows = lg.ground_case_locations(
        ["New Jersey's"],
        source="NCMEC",
        case_text="A New Jersey's task force operation.",
    )
    assert rows[0]["status"] == "grounded"
    assert rows[0]["fips"] == "34"


def test_international_source_not_ungrounded_failure(lg):
    rows = lg.ground_case_locations(
        ["Auckland"],
        source="NZ DIA",
        case_text="Police in Auckland charged the offender.",
    )
    assert rows[0]["status"] == "international"


def test_mapper_mints_readable_state_iri_when_grounds_present():
    sys.path.insert(0, str(ROOT / "ontology" / "pipeline"))
    from caselinker.graphs.features_to_cac import BASE, CaseToCAC, GRAPH_DETERMINISTIC
    from rdflib.namespace import DCTERMS, RDFS

    mapper = CaseToCAC()
    case = {
        "id": "ground_map_001",
        "source": "NJ AG",
        "locations": ["Cumberland County"],
        "location_grounds": [
            {
                "mention": "Cumberland County",
                "status": "grounded",
                "fips": "34011",
                "geoid": "34011",
                "entity_name": "Cumberland County",
                "entity_kind": "county",
                "reason": "county_in_state",
                "state_hint": "NJ",
                "hint_source": "source",
                "slug": "cumberland-county-nj",
                "gazetteer_version": "2024.1",
            }
        ],
        # Explicit empty agency_grounds so remap does not require CDE registry.
        "agencies_involved": [],
        "agency_grounds": [],
        "case_topics": [],
        "platforms_used": [],
        "severity_indicators": [],
    }
    g, _ = mapper.map_case(case)
    uri = BASE["location/cumberland-county-nj"]
    det = g.get_context(GRAPH_DETERMINISTIC)
    assert {str(o) for o in det.objects(uri, DCTERMS.identifier)} == {"fips:34011"}
    assert not any("/vocab/" in str(p) for _, p, _ in det)
    assert "Cumberland County" in {str(x) for x in det.objects(uri, RDFS.label)}
    assert "cumberland-county-nj" in mapper._location_registry
    assert uri in list(det.subjects())


def test_readable_slug_appends_geoid_on_collision(lg):
    used = {"springfield-ma"}
    slug = lg.readable_location_slug(
        entity_name="Springfield",
        mention="Springfield",
        state_hint="MA",
        fips="250670",
        entity_kind="place",
        collision_slugs=used,
    )
    assert slug == "springfield-ma-250670"


def test_svicac_releases_default_to_california():
    # Silicon Valley ICAC: 49 of its 84 releases name San Jose or California, 1 names Virginia.
    from caselinker.processing.location_grounding import source_default_state

    assert source_default_state("SVICAC") == "CA"


_DATELINE_CASES = [
    # (place, sentence, expected status, expected FIPS prefix or None)
    ("Birmingham", "WASHINGTON – A Birmingham, Ala., man and a Davenport, Fla., man were sentenced today.", "grounded", "01"),
    ("Davenport", "WASHINGTON – A Birmingham, Ala., man and a Davenport, Fla., man were sentenced today.", "grounded", "12"),
    ("Davenport", "A Davenport, Fla. County Sheriff deputy was charged.", "grounded", "12"),
    ("Kansas City", "Kansas City, Mo., police arrested a man.", "grounded", "29"),
    ("Seattle", "WASHINGTON – A Pennsylvania man and a Seattle, Wash., man were sentenced.", "grounded", "53"),
    ("Seattle", "WASHINGTON – A Seattle, Wash., man was sentenced.", "grounded", "53"),
    ("Washington", "WASHINGTON – The Justice Department announced charges.", "grounded", "11"),
    ("Washington", "Source: WASHINGTON – The Justice Department announced charges.", "grounded", "11"),
    ("Washington", "MAN SENTENCED TO 63 MONTHS IN PRISON WASHINGTON – A man was sentenced today.", "grounded", "11"),
    ("Pittsburgh", "Man Indicted in Pittsburgh Source: WASHINGTON – A man was indicted today.", "grounded", "42"),
    ("Washington", "SEATTLE, WASHINGTON – A man was sentenced today.", "grounded", "53"),
    ("Portland", "Portland, Maine, and Portland, Ore., men were charged.", "ambiguous", None),
    ("Beaver, Washington Counties", "Pennsylvania prosecutors charged residents of Beaver, Washington Counties.", "ungrounded", None),
]


@pytest.mark.parametrize(("place", "sentence", "status", "fips_prefix"), _DATELINE_CASES)
def test_printed_state_and_washington_dateline(lg, place, sentence, status, fips_prefix):
    # Issue #225: the state printed after a place wins over other states in the sentence,
    # a "WASHINGTON –" dateline is D.C. for "Washington" only, and a county list is not a state.
    r = lg.ground_case_locations([place], source=None, case_text=sentence, case_id="t225")[0]
    assert r["status"] == status, r
    if fips_prefix is None:
        assert not (r["fips"] or "").startswith("53"), r
        assert r["fips"] != "2360545", r
    else:
        assert (r["fips"] or "")[:2] == fips_prefix, r
