"""Record linkage: docket rule, missing district, held-out split, names stay out."""

from __future__ import annotations

import json

import pytest

from caselinker.linkage.districts import FEDERAL_DISTRICTS, district_from_slug
from caselinker.linkage.engine import (
    FIELDS,
    Index,
    PRECISION,
    decide,
    deterministic,
    evaluate,
    score_pair,
    extract_bare_dockets,
    extract_dockets,
    gold_groups,
    name_resolution_count,
    record_from_parts,
    split_name,
    thresholds_from_nonmatches,
)

# Slugs that appear on justice.gov URLs in the corpus. Each must name one district.
_CORPUS_SLUGS = """
ndny ne ma sdia wdmo edky sdwv sd ndia wdtx md ndfl edca mdpa id mn mt edva cdil
edtn dc sdms sdfl edpa wdnc nm mdfl edwi sdtx wdky ndok me edwa ri ks ndal wdla
nj or edtx sdga ndga sdal ct ednc sdoh wdpa wdar wdwi edny az ndtx sc wdny ndoh
sdil wdmi mdnc ndin ut edar wdva nv ndms hi co wy sdny ndca wdtn edla pr mdga vt
vi ndwv edok cdca wdwa nd ndil mdal sdin edmi de sdca gu
""".split()


def _release(**kwargs):
    base = dict(
        source="DOJ SAFE CHILDHOOD",
        source_url="https://www.justice.gov/usao-edva/pr/example",
        date_start="2024-02-26",
        status="pleaded_guilty",
        locations=["Virginia"],
        charges=["possession of child pornography"],
        text="In the Eastern District of Virginia, case 1:24-cr-10.",
    )
    base.update(kwargs)
    return record_from_parts(**base)


def _weights(**agree):
    columns = {field: {"agree": 0.0, "disagree": 0.0, "m": 0.5, "u": 0.5} for field in FIELDS}
    for field, value in agree.items():
        columns[field]["agree"] = value
    return columns


def test_office_prefixed_docket_links_across_years():
    plea = _release(case_id="plea", date_start="2024-02-26", status="pleaded_guilty")
    sentence = _release(
        case_id="sentence",
        date_start="2025-10-15",
        status="sentenced",
        sentences=["16 months"],
        text="In the Eastern District of Virginia, case 1:24-cr-10. Sentenced.",
    )
    assert deterministic(plea, sentence)
    result = decide(plea, sentence, _weights(), 5, 1)
    assert result["decision"] == "same_proceeding"
    assert result["deterministic_docket"] is True
    assert result["facets"] == ["stage_advance"]
    assert "1:24" not in str(result["agreed"])


def test_docket_outside_the_date_window_still_links():
    early = _release(case_id="early", date_start="2022-01-01", status="indicted")
    late = _release(case_id="late", date_start="2025-06-01", status="sentenced")
    stranger = _release(
        case_id="stranger",
        date_start="2025-06-01",
        status="sentenced",
        text="In the Eastern District of Virginia, case 1:20-cr-1.",
    )
    assert abs(early.ordinal - late.ordinal) > 36 * 30
    index = Index([early, late, stranger])
    assert {record.case_id for record in index.candidates("early")} == {"late"}
    assert decide(early, late, _weights(), 5, 1)["decision"] == "same_proceeding"


def _bare(case_id, text, **kw):
    return _release(case_id=case_id, text=text, **kw)


def _shared(left, right):
    return decide(left, right, _weights(), 99, 99)


@pytest.mark.parametrize(
    "text",
    ["Criminal No. 22-cr-61.", "Case No. CR-22-61.", "Criminal No. 22cr61.", "No. CR 22-61.",
     "No. CR22-61.", "No. CR\n22-61.", "Case Number: 22-cr-61."],
)
def test_shared_number_without_an_office_is_a_possible_link(text):
    first = _bare("a", "Case No. 22-cr-61.")
    second = _bare("b", text, status="sentenced")
    result = _shared(first, second)
    assert result["decision"] == "possible_link"
    assert result["shared_number_without_office"] is True


def test_bare_number_beats_a_stage_conflict():
    first = _bare("a", "Case No. 22-cr-61.", status="sentenced")
    second = _bare("b", "Case No. 22-cr-61.", status="arrested")
    assert _shared(first, second)["decision"] == "possible_link"


def test_bare_number_in_another_district_is_not_shared():
    first = _bare("a", "Case No. 22-cr-61.")
    other = _bare("b", "Case No. 22-cr-61.", source_url="https://www.justice.gov/usao-sdwv/pr/two")
    assert first.district != other.district
    assert _shared(first, other)["shared_number_without_office"] is False


@pytest.mark.parametrize("a,b", [("Case 2:22-cr-61", "Case 3:22-cr-61"), ("Case 2:22cr61", "Case 3:22cr61"),
                                  ("Case 2: 22-cr-61", "Case 3: 22-cr-61")])
def test_numbers_with_an_office_are_not_bare(a, b):
    assert extract_bare_dockets(a) == ()
    assert _shared(_bare("a", a), _bare("b", b))["shared_number_without_office"] is False


def test_same_office_and_number_is_still_same_proceeding():
    result = _shared(_bare("a", "Case 2:22-cr-61"), _bare("b", "Case 2:22-cr-61"))
    assert result["decision"] == "same_proceeding"
    assert result["shared_number_without_office"] is False


def test_hidden_docket_or_district_turns_the_bare_rule_off():
    first = _bare("a", "Case No. 22-cr-61.")
    second = _bare("b", "Case No. 22-cr-61.")
    assert decide(first, second, _weights(), 99, 99, hide_docket=True)["shared_number_without_office"] is False
    assert decide(first, second, _weights(), 99, 99, hide_fields=("district",))["shared_number_without_office"] is False


def test_bare_docket_is_not_a_key():
    assert extract_dockets("Criminal No. 22-cr-61.") == ()
    assert extract_dockets("Case No. 2:22-cr-61.") == ((2, 22, 61),)


def test_different_districts_do_not_share_a_docket():
    virginia = _release(
        case_id="va",
        source_url="https://www.justice.gov/usao-edva/pr/one",
        text="Case 2:22-cr-61 in the Eastern District of Virginia.",
    )
    west_virginia = _release(
        case_id="wv",
        source_url="https://www.justice.gov/usao-sdwv/pr/two",
        text="Case 3:22-cr-61.",
        locations=["West Virginia"],
    )
    assert virginia.district == "Eastern District of Virginia"
    assert west_virginia.district == "Southern District of West Virginia"
    assert not deterministic(virginia, west_virginia)
    result = decide(virginia, west_virginia, _weights(docket_full=20), 5, 1)
    assert result["decision"] != "same_proceeding"


def test_missing_district_cannot_be_a_deterministic_link():
    unnamed = _release(
        case_id="no-district",
        source_url="",
        text="Case 2:22-cr-61 was charged.",
        locations=[],
    )
    named = _release(case_id="named", text="Case 2:22-cr-61 in the Eastern District of Virginia.")
    assert unnamed.district is None
    assert named.docket_full & unnamed.docket_full
    assert not deterministic(unnamed, named)
    result = decide(unnamed, named, _weights(docket_full=20), 5, 1)
    assert result["decision"] == "possible_link"


def test_usao_slug_supplies_the_district_the_text_omits():
    from_url = _release(case_id="url", text="Case 1:24-cr-10 was charged. No district sentence here.")
    from_text = _release(
        case_id="text",
        source_url="",
        text="In the Eastern District of Virginia, case 1:24-cr-10.",
    )
    assert from_url.district == "Eastern District of Virginia"
    assert deterministic(from_url, from_text)


def test_shared_operation_is_not_a_proceeding():
    left = _release(case_id="a", text="Operation Glass House in Virginia.", operations=["Glass House"])
    right = _release(
        case_id="b",
        text="Operation Glass House in Virginia, a different defendant.",
        operations=["Glass House"],
        date_start="2024-04-01",
    )
    assert not left.docket_full and not right.docket_full
    result = decide(left, right, _weights(charge=20, district=20), 1, 0)
    assert result["decision"] == "non_link"


def test_hiding_district_drops_the_pair_below_the_cutoff():
    left = _release(case_id="left")
    right = _release(case_id="right", date_start="2024-11-01", status="sentenced")
    weights = _weights(district=2.29, stage=0.25, agency=0.70, charge=0.01, sentence=0.58)
    high, _ = score_pair(left, right, weights, hide_docket=True)
    low, agreed = score_pair(left, right, weights, hide_docket=True, hide_fields=("district",))
    assert high >= 2.0
    assert low < 2.0
    assert "district" not in agreed
    result = decide(left, right, weights, 4, 2.0, hide_docket=True, hide_fields=("district",))
    assert result["decision"] == "non_link"
    assert result["deterministic_docket"] is False


def test_pinned_weights_need_district_to_clear_possible():
    from caselinker.linkage.engine import PARAMETERS_PATH
    if not PARAMETERS_PATH.is_file():
        pytest.skip("parameters.json is absent")
    raw = json.loads(PARAMETERS_PATH.read_text(encoding="utf-8"))
    without_district = sum(
        column["agree"] for name, column in raw["weights"].items() if name != "district"
    )
    assert without_district < raw["thresholds"]["possible"]
    hidden = raw.get("heldout_without_district")
    if hidden is not None:
        assert hidden["at_possible_link"] == 0
        assert hidden["pairs"] == raw["heldout"]["pairs"]


def test_score_alone_is_not_a_same_proceeding():
    left = _release(case_id="left", text="Charged in Virginia.", status="charged", agencies=["fbi"])
    right = _release(case_id="right", text="Charged in Virginia.", status="charged", agencies=["fbi"], date_start="2024-05-01")
    assert not deterministic(left, right)
    result = decide(left, right, _weights(district=10, agency=10), 100, 1)
    assert result["decision"] == "possible_link"
    assert result["deterministic_docket"] is False


def test_thresholds_come_from_nonmatches_only():
    link_at, possible_at = thresholds_from_nonmatches([0.0] * 90 + [1.0] * 10)
    assert link_at <= 1
    assert possible_at <= 1
    assert link_at >= possible_at


def test_heldout_groups_are_not_the_training_groups():
    records = []
    for number in range(6):
        docket = f"1:24-cr-{100 + number}"
        for side, status, date in (("plea", "pleaded_guilty", "2024-03-01"), ("sentence", "sentenced", "2024-11-01")):
            records.append(_release(
                case_id=f"g{number}-{side}",
                date_start=date,
                status=status,
                text=f"In the Eastern District of Virginia, case {docket}.",
            ))
    # In-block non-matches: same state and month, no docket.
    for number in range(8):
        records.append(_release(
            case_id=f"other-{number}",
            date_start="2024-03-15",
            status="charged",
            text="A charge in Virginia with no docket number.",
        ))
    groups = gold_groups(records)
    assert len(groups) == 6
    report = evaluate(records, nonmatch_size=30)
    train = {case_id for group in groups if split_name(group) == "train" for case_id in group}
    held = {case_id for group in groups if split_name(group) == "heldout" for case_id in group}
    assert train and held and not (train & held)
    assert report["heldout"]["pairs"] == sum(
        1 for group in groups if split_name(group) == "heldout"
    )
    assert report["precision"] == PRECISION
    assert "do not separate matches" in report["recall_scope"]


def test_name_count_returns_no_name():
    count = name_resolution_count([
        ({"ashcombe"}, {"ashcombe"}, True),
        ({"ashcombe"}, {"quillfeather"}, True),
        ({"ashcombe"}, {"ashcombe"}, False),
    ])
    assert count == 1
    assert isinstance(count, int)


def test_slug_parser_covers_the_corpus_offices():
    assert district_from_slug("edva") == "Eastern District of Virginia"
    assert district_from_slug("sdwv") == "Southern District of West Virginia"
    assert district_from_slug("md") == "District of Maryland"
    assert district_from_slug("mdpa") == "Middle District of Pennsylvania"
    assert district_from_slug("nd") == "District of North Dakota"
    assert district_from_slug("sd") == "District of South Dakota"
    assert district_from_slug("ndia") == "Northern District of Iowa"
    assert district_from_slug("cdil") == "Central District of Illinois"
    assert district_from_slug("dc") == "District of Columbia"
    missing = [slug for slug in _CORPUS_SLUGS if district_from_slug(slug) is None]
    assert not missing


def test_district_table_matches_the_extractor():
    from caselinker.processing.pattern.assertion_patterns import _FEDERAL_DISTRICTS
    assert FEDERAL_DISTRICTS == _FEDERAL_DISTRICTS


def test_district_case_counts_candidates_that_lack_one():
    from caselinker.linkage.engine import default_db, links_for_case
    from tests.corpus import skip_unless_cases
    skip_unless_cases(default_db(), "doj_safe_childhood_2024_433")
    result = links_for_case("doj_safe_childhood_2024_433")
    missing = result["candidates_without_district"]
    # Pin the live 14,564-case corpus. A changed count is a linker or corpus change.
    assert result["candidates_scored"] == 164
    assert missing["count"] == 25
    assert missing["count"] < result["candidates_scored"]
    assert "non_link" in missing["note"]
    assert "NCMEC" in missing["note"]


def test_pinned_gold_groups_match_the_extractor():
    from caselinker.linkage.engine import GOLD_PATH, default_db, gold_groups, load_records_with_text
    from tests.corpus import skip_unless_cases
    db = default_db()
    if not GOLD_PATH.is_file():
        pytest.skip("pinned gold list is absent")
    pinned = json.loads(GOLD_PATH.read_text(encoding="utf-8"))
    skip_unless_cases(db, *(cid for group in pinned["groups"] for cid in group))
    groups = [list(group) for group in gold_groups(load_records_with_text(db))]
    assert pinned["extractor"] == "office-prefixed-docket-v1"
    assert pinned["groups"] == groups


def test_an_open_ended_term_is_compared_by_its_minimum():
    from caselinker.linkage.engine import sentence_months

    assert sentence_months(["25 years to life"]) == {300}
    assert sentence_months(["sentenced to life", "90 months to life"]) == {12000, 90}
    assert sentence_months(["20 years", "to life without parole"]) == {240, 12000}
