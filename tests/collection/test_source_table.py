"""data/sources.toml: every source reaches its label, its splitter, its state and its card.

No network. The text copies the build_press_pdf layout; the people and slugs are made up.
"""

import pytest

from caselinker.ingestion.ingestion import detect_source_from_content, get_source_url_fallback
from caselinker.processing.batching import case_batching
from caselinker.processing.location_grounding import source_default_state
from caselinker.sources import all_sources, count_family, find_source, page_cards

# label, PDF name, case id prefix. A new source adds one line here.
STORED = [
    ("NCMEC", "2022 NCMEC.pdf", "ncmec"),
    ("GBI", "GBI_CEACC_Combined.pdf", "gbi"),
    ("Texas AG", "texas_ag.pdf", "texas_ag"),
    ("AZICAC", "2011 Cases and Arrests – AZICAC.ORG.pdf", "azicac"),
    ("Idaho ICAC", "Idaho_ICAC_All.pdf", "idaho_icac"),
    ("Michigan ICAC", "Michigan ICAC.pdf", "michigan_icac"),
    ("SVICAC", "SVICAC_All.pdf", "svicac"),
    ("TBI ICAC", "TBI_ICAC_All.pdf", "tbi_icac"),
    ("SCAG ICAC", "SCAG_ICAC_All.pdf", "scag_icac"),
    ("NEWYORK SP", "NYSP_ICAC_All.pdf", "newyork_sp"),
    ("ILLINOIS AG", "ILLNOISAG_ICAC_All.pdf", "illinois_ag"),
    ("AFP", "AFP_CSEA_All.pdf", "afp"),
    ("QPS", "QPS_CSEA_All.pdf", "qps"),
    ("BRAZIL PF", "BRAZIL_PF_CSEA_All.pdf", "brazil_pf"),
    ("EUROPOL", "EUROPOL_CSEA_All.pdf", "europol"),
    ("NCA", "NCA_CSEA_All.pdf", "nca"),
    ("WCSO", "Washoe_ICAC_All.pdf", "wcso"),
    ("FRESNO SO", "FRESNOSO_ICAC_All.pdf", "fresno_so"),
    ("OSCEOLA SO", "OSCEOLASO_ICAC_All.pdf", "osceola_so"),
    ("LAPD", "LAPD_ICAC_All.pdf", "lapd"),
    ("CSPD", "CSPD_ICAC_All.pdf", "cspd"),
    ("SPD", "SPD_Blotter_ICAC_All.pdf", "spd"),
    ("SDPD", "SDPD_ICAC_All.pdf", "sdpd"),
    ("SOUTH FLORIDA ICAC", "SouthFlorida_ICAC_All.pdf", "south_florida_icac"),
    ("NJ AG", "NJOAG_ICAC_All.pdf", "nj_ag"),
    ("VT AG", "VTAG_ICAC_All.pdf", "vt_ag"),
    ("OHIO AG", "OHIOAG_ICAC_All.pdf", "ohio_ag"),
    ("DE AG", "DEAG_ICAC_All.pdf", "de_ag"),
    ("ANCHORAGE PD", "ANCHORAGEPD_ICAC_All.pdf", "anchorage_pd"),
    ("NASHVILLE PD", "NASHVILLEPD_ICAC_All.pdf", "nashville_pd"),
    ("LA SP", "LASP_ICAC_All.pdf", "la_sp"),
    ("OCPO", "OCPO_ICAC_All.pdf", "ocpo"),
    ("KY AG", "KYAG_ICAC_All.pdf", "ky_ag"),
    ("MCAO", "MCAO_ICAC_All.pdf", "mcao"),
    ("SACRAMENTO SO", "SACSO_ICAC_All.pdf", "sacramento_so"),
    ("SEDGWICK SO", "SEDGWICKSO_ICAC_All.pdf", "sedgwick_so"),
    ("UT AG", "UTAG_ICAC_All.pdf", "ut_ag"),
    ("WA AG", "WAAG_ICAC_All.pdf", "wa_ag"),
    ("OREGON DOJ", "OREGON_DOJ_ICAC_All.pdf", "oregon_doj"),
    ("MS AG", "MSAG_ICAC_All.pdf", "ms_ag"),
    ("MT DOJ", "MTDOJ_ICAC_All.pdf", "mt_doj"),
    ("NM AG", "NMAG_ICAC_All.pdf", "nm_ag"),
    ("NC SBI", "NCSBI_ICAC_All.pdf", "nc_sbi"),
    ("LA AG", "LAAG_ICAC_All.pdf", "la_ag"),
    ("HI AG", "HIAG_ICAC_All.pdf", "hi_ag"),
    ("CCSAO", "CCSAO_ICAC_All.pdf", "ccsao"),
    ("WY DCI", "WYDCI_ICAC_All.pdf", "wy_dci"),
    ("IA DCI", "IADCI_ICAC_All.pdf", "ia_dci"),
    ("SD AG", "SDAG_ICAC_All.pdf", "sd_ag"),
    ("KY SP", "KYSP_ICAC_All.pdf", "ky_sp"),
    ("NE SP", "NESP_ICAC_All.pdf", "ne_sp"),
    ("ARMY CID", "ARMYCID_ICAC_All.pdf", "army_cid"),
    ("USSS", "USSS_ICAC_ALL.pdf", "usss"),
    ("ICE", "ICE_CHILD_ALL.pdf", "ice"),
    ("AF OSI", "AF_OSI_CHILD_ALL.pdf", "af_osi"),
    ("NCIS", "NCIS_CHILD_ALL.pdf", "ncis"),
    ("CBP", "CBP_CHILD_ALL.pdf", "cbp"),
    ("US MARSHALS", "USMS_CHILD_All.pdf", "us_marshals"),
    ("LVMPD", "LVMPD_ICAC_All.pdf", "lvmpd"),
    ("SJPD", "SJPD_ICAC_All.pdf", "sjpd"),
    ("RI AG", "RIAG_ICAC_All.pdf", "ri_ag"),
    ("FL AG", "FLAG_ICAC_All.pdf", "fl_ag"),
    ("ARKANSAS DPS", "ARKDPS_ICAC_All.pdf", "arkansas_dps"),
    ("ALEA", "alea_icac_news.pdf", "alea"),
    ("WI DOJ", "WIDOJ_ICAC_All.pdf", "wi_doj"),
    ("NZ DIA", "NZDIA_CSEA_All.pdf", "nz_dia"),
    ("DOJ AI CSAM", "DOJ_AI_CSAM_2026_new.pdf", "doj_ai_csam"),
    ("DOJ SAFE CHILDHOOD", "DOJ_SAFE_CHILDHOOD.pdf", "doj_safe_childhood"),
    ("DOJ CEOS", "DOJ_BULK.pdf", "doj_ceos"),
    ("PA AG", "PAAG_ICAC_All.pdf", "pa_ag"),
    ("ALERT ICE", "ALERT_ICE_CSEA_All.pdf", "alert_ice"),
    ("MDSP", "MDSP_CSEA_All.pdf", "mdsp"),
    ("SCOTLAND POLICE", "SCOTLAND_POLICE_CSEA_All.pdf", "scotland_police"),
    ("NOVA ICAC", "NOVA_ICAC_All.pdf", "nova_icac"),
    ("MN BCA", "MNBCA_CSEA_All.pdf", "mn_bca"),
    ("NBI", "NBI_CSEA_All.pdf", "nbi"),
    ("GARDA", "GARDA_CSEA_All.pdf", "garda"),
    ("SAN BERNARDINO DA", "SANBERNARDINODA_ICAC_All.pdf", "san_bernardino_da"),
    ("SACRAMENTO DA", "SACRAMENTODA_ICAC_All.pdf", "sacramento_da"),
    ("TULARE DA", "TULAREDA_ICAC_All.pdf", "tulare_da"),
    ("FAIRFAX PD", "FAIRFAXPD_ICAC_All.pdf", "fairfax_pd"),
    ("ECPO", "ECPO_ICAC_All.pdf", "ecpo"),
    ("MI AG", "MIAG_ICAC_All.pdf", "mi_ag"),
    ("CHARLES SO", "CHARLESSO_ICAC_All.pdf", "charles_so"),
    ("LAFOURCHE SO", "LAFOURCHESO_ICAC_All.pdf", "lafourche_so"),
    ("PALM BEACH SO", "PALMBEACHSO_ICAC_All.pdf", "palm_beach_so"),
    ("PLYMOUTH DA", "PLYMOUTHDA_ICAC_All.pdf", "plymouth_da"),
    ("BOSTON PD", "BOSTONPD_ICAC_All.pdf", "boston_pd"),
    ("DOUGLAS SO", "DOUGLASSO_ICAC_All.pdf", "douglas_so"),
    ("DOJ ARCHIVES", "DOJ_ARCHIVES_All.pdf", "doj_archives"),
]
# Recognized, but no case has come from them yet.
WITHOUT_CASES = {"VA AG", "CO CBI", "SPF", "FBI"}
TWO_RELEASES = """Man Arrested on Child Sexual Abuse Material Charges
March 3, 2025
Publication date: 2025-03-03
Source: https://agency.example.gov/news/example-release-1001/
Corin Ashcombe, 34, was arrested and charged with possession of child sexual abuse material after a
CyberTip from the National Center for Missing and Exploited Children.

Woman Sentenced for Soliciting a Minor Online
June 9, 2026
Publication date: 2026-06-09
Source: https://agency.example.gov/news/example-release-1002/
Reese Thistlewood, 41, was sentenced to 8 years in prison for soliciting a minor online, following an
Internet Crimes Against Children Task Force investigation.
"""


def test_the_table_and_this_list_name_the_same_sources():
    labels = [s.label for s in all_sources()]
    assert len(labels) == len(set(labels))
    assert set(labels) == {row[0] for row in STORED} | WITHOUT_CASES


@pytest.mark.parametrize("label, pdf, prefix", STORED)
def test_the_pdf_name_gives_the_source(label, pdf, prefix):
    assert detect_source_from_content("", pdf) == label
    assert find_source(label).id_prefix == prefix


@pytest.mark.parametrize("label, pdf, prefix", STORED)
def test_two_releases_become_two_cases(label, pdf, prefix):
    """Also for NCMEC, GBI, Texas AG, AZICAC and Idaho ICAC, whose first PDFs have layouts of their own."""
    cases = case_batching(TWO_RELEASES, org_name=label.lower(), source=label, source_file=pdf)
    ids = [f"{prefix}_2025_001", f"{prefix}_2026_001"]
    if label == "DOJ ARCHIVES":  # these ids take the year from the address, or 2008
        ids = ["doj_archives_2008_001", "doj_archives_2008_002"]
    assert [c["case_id"] for c in cases] == ids
    assert [c["source_url"][-5:] for c in cases] == ["1001/", "1002/"]


@pytest.mark.parametrize("source", [s for s in all_sources() if s.page], ids=lambda s: s.label)
def test_every_source_with_a_card_has_a_link_and_a_place(source):
    assert get_source_url_fallback(source.label) == source.link
    assert source.link.startswith("https://")
    assert bool(source.state) == (source.country == "US" and not source.federal)
    assert source_default_state(source.label) == source.state


def test_words_inside_other_words_do_not_count():
    for name in ("police_child_cases.pdf", "justice_child_cases.pdf", "office_child_cases.pdf"):
        assert detect_source_from_content("", name) == "Other"
    assert detect_source_from_content("", "ICE_CHILD_ALL.pdf") == "ICE"
    assert detect_source_from_content("", "GBI2024.pdf") == "GBI"


def test_ice_links_to_ice():
    """The old lookup searched the Sources page for "ice" and found "Police Scotland" first."""
    assert "ice.gov" in get_source_url_fallback("ICE")


def test_each_label_with_cases_is_counted_by_one_card():
    counted = [label for card in page_cards() for label in card["labels"]]
    assert len(counted) == len(set(counted))
    assert {row[0].upper() for row in STORED} <= set(counted)


def test_the_source_count_folds_two_doj_labels():
    assert count_family() == {"DOJ AI CSAM": "DOJ SAFE CHILDHOOD", "DOJ ARCHIVES": "DOJ CEOS"}
    assert len(page_cards()) == len(STORED) - 2 == 88


def test_card_texts_are_neutral():
    """The Sources page says "child exploitation". Only a link's address may hold an agency's own search words."""
    for card in page_cards():
        shown = [card["title"], card["about"], *(link["label"] for link in card["links"])]
        assert not [text for text in shown if "sexual" in text.lower()]
