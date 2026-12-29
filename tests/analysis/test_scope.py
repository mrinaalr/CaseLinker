"""Press releases and court cases read as one corpus: a prosecution counts once. Every case is made up."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "run"))
from corpus_cache import scope_key  # noqa: E402

from caselinker.analysis.scope import cases_in_scope, corpus_version, join  # noqa: E402


def outcome(status, charges=(), sentences=()):
    return {"status": status, "charges": json.dumps([{"charge": c, "count": 1} for c in charges]), "sentences": json.dumps(list(sentences))}


def press(case_id="tx_ag_2021_001", **more):
    return {"id": case_id, "source": "TX_AG", "date_start": "2021-04-01", "platforms_used": ["Kik"], "agencies_involved": ["FBI"], "victim_count": None,
            "prosecution_outcome": outcome("charged", ["enticement"]), **more}


def court(case_id="pacer_x", releases=("tx_ag_2021_001",), **more):
    return {"id": case_id, "source": "PACER", "date_start": "2021-03-09", "platforms_used": ["Kik", "Snapchat"], "agencies_involved": [], "victim_count": 2,
            "prosecution_outcome": outcome("sentenced", ["Enticement", "possession"], ["120 months"]), "updated_at": "2021",
            "extracted_features": {"legal_context": {"federal_districts": ["Western District of Texas"]}}, "linked_cases": [{"case_id": r, "method": "defendant"} for r in releases], **more}


class Storage:
    def __init__(self, releases, filed):
        self.releases, self.filed = releases, filed

    def get_all_cases(self, include_raw_data=True):
        return [dict(c) for c in self.releases]

    def get_document_cases(self):
        return [dict(c) for c in self.filed]


def test_a_release_and_its_court_case_are_one_case_with_what_both_say():
    [case] = join([press()], [court()])
    assert (case["id"], case["source"], case["date_start"], case["court_case_ids"]) == ("tx_ag_2021_001", "TX_AG", "2021-04-01", ["pacer_x"])
    assert (case["platforms_used"], case["agencies_involved"], case["victim_count"]) == (["Kik", "Snapchat"], ["FBI"], 2)
    got = case["prosecution_outcome"]
    assert got["status"] == "sentenced" and [c["charge"] for c in json.loads(got["charges"])] == ["enticement", "possession"]
    assert json.loads(got["sentences"]) == ["120 months"]


def test_what_the_release_says_is_kept_where_the_filings_say_less():
    [case] = join([press(victim_count=5, prosecution_outcome=outcome("convicted"))], [court(prosecution_outcome=outcome("indicted"), platforms_used=[])])
    assert (case["victim_count"], case["prosecution_outcome"]["status"], case["platforms_used"]) == (5, "convicted", ["Kik"])


def test_the_stored_rows_are_not_changed():
    release, filed = press(), court()
    before = json.dumps([release, filed], sort_keys=True)
    join([release], [filed])
    assert json.dumps([release, filed], sort_keys=True) == before


def test_two_releases_about_one_prosecution_stay_two_and_an_unlinked_court_case_is_one_more():
    releases = [press(), press("tx_ag_2021_002"), press("tx_ag_2021_003")]
    joined = join(releases, [court(releases=("tx_ag_2021_001", "tx_ag_2021_002")), court("pacer_alone", ()), court("pacer_gone", ("ut_ag_1999_001",))])
    assert [c["id"] for c in joined] == ["tx_ag_2021_001", "tx_ag_2021_002", "tx_ag_2021_003", "pacer_alone", "pacer_gone"]
    assert ["Snapchat" in c["platforms_used"] for c in joined[:3]] == [True, True, False]


@pytest.mark.parametrize("scope, ids", [("all", ["tx_ag_2021_001"]), ("press", ["tx_ag_2021_001"]), ("pacer", ["pacer_x"])])
def test_each_scope_gives_its_cases(scope, ids):
    cases = cases_in_scope(Storage([press()], [court()]), scope)
    assert [c["id"] for c in cases] == ids
    assert ("Snapchat" in cases[0]["platforms_used"]) == (scope != "press")
    assert ("Texas" in (cases[0].get("locations") or [])) == (scope != "press")  # the state of the district


def test_without_court_cases_every_answer_is_the_one_for_press_releases():
    storage = Storage([press()], [])
    assert cases_in_scope(storage) == cases_in_scope(storage, "press") == [press()] and cases_in_scope(storage, "pacer") == []
    assert scope_key("all", ["a_2021_001"], []) == scope_key("press", ["a_2021_001"], [])


def test_an_unknown_scope_is_refused():
    with pytest.raises(ValueError, match="all, press, pacer"):
        cases_in_scope(Storage([], []), "court")


def test_a_stored_answer_of_one_scope_is_never_read_as_another():
    ids = ["tx_ag_2021_001", "tx_ag_2021_002"]
    keys = {scope: scope_key(scope, ids, [court(), court("pacer_alone", ())]) for scope in ("press", "all", "pacer")}
    assert keys["press"][0] == 2 and len({k[0] for k in keys.values()}) == len({k[1] for k in keys.values()}) == 3
    assert {s: set(k[2]) for s, k in keys.items()} == {"press": set(ids), "all": {*ids, "pacer_alone"}, "pacer": {"pacer_x", "pacer_alone"}}


def test_the_version_follows_what_court_cases_say_and_not_when_they_were_stored():
    assert corpus_version([court()]) == corpus_version([court(updated_at="2027")]) != corpus_version([court(victim_count=3)])
    assert corpus_version([court()]) != corpus_version([court(releases=())]) and corpus_version([]) == ""
