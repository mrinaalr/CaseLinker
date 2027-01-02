"""Legacy /usao/<office>/ URLs: district parsing and 2010 archive year cap."""

from caselinker.linkage.districts import district_from_url, state_from_url
from caselinker.processing.batching import _resolve_doj_archives_batch_year


def test_legacy_usao_district_from_url():
    assert district_from_url("https://www.justice.gov/archive/usao/gan/pr/2009/01.html") == "Northern District of Georgia"
    assert district_from_url("https://www.justice.gov/archive/usao/nv/pr/2010/02.html") == "District of Nevada"
    assert district_from_url("https://www.justice.gov/usao/mie/pr/2008/03.html") == "Eastern District of Michigan"
    assert district_from_url("https://www.justice.gov/archive/usao/zz/pr/2009/01.html") is None
    assert district_from_url("https://www.justice.gov/archive/usao/gac/pr/2009/01.html") is None


def test_modern_usao_slug_still_works():
    assert district_from_url("https://www.justice.gov/usao-ndga/pr/example") == "Northern District of Georgia"
    assert district_from_url("https://www.justice.gov/usao-md/pr/example") == "District of Maryland"


def test_usao_archive_allows_years_up_to_2010():
    assert _resolve_doj_archives_batch_year(
        "https://www.justice.gov/archive/usao/nv/pr/2010/example.html", "2010"
    ) == "2010"
    assert _resolve_doj_archives_batch_year(
        "https://www.justice.gov/archive/usao/gan/pr/2009/example.html", "2009"
    ) == "2009"
    assert _resolve_doj_archives_batch_year(
        "https://www.justice.gov/archive/usao/gan/pr/2009/example.html", "2015"
    ) == "2009"


def test_non_usao_archive_stays_capped_at_2008():
    assert _resolve_doj_archives_batch_year(
        "https://www.justice.gov/archive/criminal/ceos/2010/doc.pdf", "2010"
    ) == "2008"
    assert _resolve_doj_archives_batch_year(
        "https://www.justice.gov/archive/criminal/ceos/2007/doc.pdf", "2007"
    ) == "2007"


def test_state_from_url():
    assert state_from_url("https://www.justice.gov/usao-edky/pr/made-up") == "KY"
    assert state_from_url("https://www.justice.gov/usao-dc/pr/made-up") == "DC"
    assert state_from_url("https://www.justice.gov/archive/usao/gan/pr/2009/01.html") == "GA"
    assert state_from_url("https://www.justice.gov/opa/pr/made-up") is None
    assert state_from_url("") is None
