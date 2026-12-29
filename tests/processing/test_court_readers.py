"""What the court readers take from a filing, and what they leave. Every filing here is made up."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pymupdf
import pytest

from caselinker import pipeline
from caselinker.processing.court import facts as F
from caselinker.processing.court.case import read_case
from caselinker.processing.court.snippets import WITHHELD, Snippets
from caselinker.processing.document_kinds import pacer

CAPTION = "IN THE UNITED STATES DISTRICT COURT\nFOR THE WESTERN DISTRICT OF TEXAS\nUNITED STATES OF AMERICA\nv.\nQUILLON MARDEN\nDefendant.\n"


def filing(doc_type, *pages, filing_id=None, entry=1):
    return {
        "filing_id": filing_id or doc_type, "doc_type": doc_type, "type_from": "title", "docket_entry": entry, "source_file": "made_up.pdf",
        "first_page": 1, "last_page": len(pages), "pages": [{"page": i, "method": "text_layer", "text": t} for i, t in enumerate(pages, 1)],
    }


def record(*filings):
    return {"id": "pacer_made_up", "source": "PACER", "source_files": ["made_up.pdf"], "document_kind": "pacer", "filings": list(filings)}


def values(facts, field):
    return [f.value for f in facts if f.field == field]


def read(doc_type, *pages):
    return F.read_facts(record(filing(doc_type, *pages)))


# --- charges ----------------------------------------------------------------------------------


def test_citation_forms():
    text = (
        "18 U.S.C. §§ 2251(a) and (e); Title 18, United States Code, Sections 2252A(a)(2)(A) and 2252A(b)(1); 18:2422(b); "
        "18 U.S.C. § 2252(a)(l)"
    )
    assert [(t, s, sub) for t, s, sub, _, _ in F.statutes_in(text)] == [
        ("18", "2251", "(a)"), ("18", "2251", "(e)"), ("18", "2252A", "(a)(2)(A)"), ("18", "2252A", "(b)(1)"), ("18", "2422", "(b)"), ("18", "2252", "(a)(1)"),
    ]


@pytest.mark.parametrize(
    "citation, charge",
    [
        (("18", "2251", "(a)"), "production of child pornography"),
        (("18", "2251", "(d)(1)"), "advertising child pornography"),
        (("18", "2252A", "(a)(5)(B)"), "possession of child pornography"),
        (("18", "2252A", "(a)(2)(A)"), "receipt or distribution of child pornography"),
        (("18", "2422", "(b)"), "coercion and enticement of a minor"),
        (("18", "2251", "(e)"), None),  # the penalty subsection
        (("18", "2253", ""), None),  # forfeiture
        (("28", "2251", "(a)"), None),  # habeas, another title
    ],
)
def test_offense_of_a_statute(citation, charge):
    known = F.offense(*citation)
    assert (known and known[0]) == charge


INDICTMENT = (
    CAPTION
    + "INDICTMENT\nTHE GRAND JURY CHARGES:\nCOUNT ONE\nOn or about March 3, 2021, within the Western District of Texas, the defendant did knowingly persuade a minor.\n"
    "In violation of Title 18, United States Code, Section 2422(b).\n"
    "COUNT TWO\nFrom in or around May 2020 and continuing through in or around June 2021, in the Western District of Texas, the defendant did knowingly receive files.\n"
    "In violation of Title 18, United States Code, Sections 2252A(a)(2)(A) and (b)(1).\n"
)
FORFEITURE = "NOTICE OF FORFEITURE\nUpon conviction the defendant shall forfeit property under a violation of Title 18, United States Code, Section 2251(a).\n"


def test_indictment_gives_each_count_its_statute_and_dates():
    facts = read("indictment", INDICTMENT, FORFEITURE)
    assert [(f.count, f.value["statute"]) for f in facts if f.field == "charge"] == [(1, "18 U.S.C. 2422(b)"), (2, "18 U.S.C. 2252A(a)(2)(A)")]
    assert [(f.count, f.value) for f in facts if f.field == "offense_date"] == [
        (1, {"start": "2021-03-03", "end": "2021-03-03"}), (2, {"start": "2020-05", "end": "2021-06"}),
    ]
    assert {f.standing for f in facts} == {"ALLEGATION"}


def test_complaint_leaves_out_the_affiants_authority_and_the_dates_of_the_story():
    facts = read(
        "complaint",
        CAPTION + "I am authorized by law to enforce the laws of the United States, including 18 U.S.C. § 2251(a).\n"
        "On or about August 8, 2021, the defendant wrote to the child.\n"
        "On or about May 2, 2021, in the Western District of Texas, the defendant violated 18 U.S.C. § 2252A(a)(5)(B).\n",
    )
    assert [v["statute"] for v in values(facts, "charge")] == ["18 U.S.C. 2252A(a)(5)(B)"]
    assert values(facts, "offense_date") == [{"start": "2021-05-02", "end": "2021-05-02"}]


def test_plea_names_the_offense_pleaded_to():
    facts = read("plea_agreement", CAPTION + "The defendant agrees to plead guilty to Count One, a violation of 18 U.S.C. § 2252A(a)(5)(B).\n" + "x " * 600 + "The maximum under 18 U.S.C. § 2251(a) does not apply.")
    assert [(f.value["statute"], f.standing) for f in facts if f.field == "plea"] == [("18 U.S.C. 2252A(a)(5)(B)", "ADMITTED")]


# --- sentences --------------------------------------------------------------------------------


def judgment(term, guilty="☒ pleaded guilty to count(s) 1 of the Indictment\n☐ was found guilty on count(s)\nafter a plea of not guilty."):
    return filing(
        "judgment",
        CAPTION + f"JUDGMENT IN A CRIMINAL CASE\n{guilty}\nTitle & Section\nNature of Offense\n18 U.S.C. § 2422(b)\nEnticement\n03/03/2021\n1\n",
        "IMPRISONMENT\nThe defendant is hereby committed to the custody of the Federal Bureau of Prisons to be imprisoned for a total term of:\n"
        f"{term}\nThe court makes the following recommendations: 30 days of evaluation.\nSUPERVISED RELEASE\n"
        "Upon release you will be on supervised release for a term of: 10 years\n",
    )


@pytest.mark.parametrize(
    "term, value",
    [
        ("240 months", {"months": 240}),
        ("TWENTY (20) YEARS", {"months": 240}),
        ("LIFE", {"life": True}),
        ("120 months on Count 1 and 60 months on Count 2, to run concurrently", {"months": 120}),
        ("ten (10) years on count 1 and fifteen (15) years on count 2, consecutively. A total prison term of twenty-five (25) years", {"months": 300}),
        ("60 months as to Count One of the Superseding Indictment and 120 months as to Count Two, concurrently", {"months": 120}),
        ("120 months on Count 1, consecutive to the sentence in another case", {"months": 120}),
        ("120 months on Count 1 and 60 months on Count 2, to run consecutively", {"unknown_total": True}),
        ("240 months on each of Counts One and Two, consecutively", {"unknown_total": True}),
        ("360 months. This term consists of 180 months on Count 1 and 180 months on Count 5, consecutive to Count 1", {"months": 360}),
    ],
)
def test_prison_term(term, value):
    facts = F.read_facts(record(judgment(term)))
    assert values(facts, "prison_term") == [value]
    assert values(facts, "supervised_release") == [{"months": 120}]
    assert values(facts, "guilt") == [{"by": "guilty_plea"}]


def test_consecutive_terms_with_no_total_are_not_added_up():
    made = judgment("x").copy()
    made["pages"][1]["text"] = made["pages"][1]["text"].replace("total term of:\nx", "term of 120 months on Count 1 and 60 months on Count 2, consecutive to Count 1")
    facts = F.read_facts(record(made))
    assert values(facts, "prison_term") == [{"unknown_total": True}]
    outcome = read_case(record(made))["extracted_features"]["prosecution_outcome"]
    assert outcome["booking_status"] == "sentenced" and outcome["sentences"] == ["120 months supervised release"]


def test_only_a_judgment_or_docket_states_a_sentence():
    text = CAPTION + "The defendant faces a maximum of 30 years. He was committed to the custody of the state for 24 months in 2004.\n"
    for doc_type in ("complaint", "indictment", "plea_agreement", "sentencing_memorandum", "statement_of_facts"):
        assert not values(read(doc_type, text), "prison_term"), doc_type


DOCKET = """U.S. District Court
WESTERN DISTRICT OF TEXAS
Defendant (1)
QUILLON MARDEN
Pending Counts
Disposition
18:2422(b) COERCION OR ENTICEMENT OF MINOR
(1)
Defendant sentenced to 168 months of imprisonment, followed by ten (10) years of Supervised Release.
Highest Offense Level (Opening)
Felony
Terminated Counts
Disposition
18:2251(a) SEXUAL EXPLOITATION OF CHILDREN
(2)
DISMISSED ON GOVERNMENT MOTION
Highest Offense Level (Terminated)
Felony
Defendant (2)
SECOND PERSON
Pending Counts
Disposition
18:2252A(a)(5)(B) POSSESSION OF CHILD PORNOGRAPHY
(3-4)
Highest Offense Level (Opening)
"""


def test_docket_sheet_gives_each_defendant_their_own_counts():
    facts = read("docket", DOCKET)
    assert [(f.count, f.value["statute"], f.value["defendant"]) for f in facts if f.field == "conviction"] == [(1, "18 U.S.C. 2422(b)", 1)]
    assert [(f.count, f.value["statute"], f.value["defendant"]) for f in facts if f.field == "charge"] == [
        (3, "18 U.S.C. 2252A(a)(5)(B)", 2), (4, "18 U.S.C. 2252A(a)(5)(B)", 2),
    ]
    assert values(facts, "prison_term") == [{"months": 168, "defendant": 1}]
    assert values(facts, "supervised_release") == [{"months": 120, "defendant": 1}]


# --- what a filing mentions and does not charge ---------------------------------------------------


@pytest.mark.parametrize(
    "sentence",
    [
        "Before that he was convicted in the District of Oregon, in another case, of production of child pornography, in violation of 18 U.S.C. § 2251(a).",
        "Upon conviction of any offense in violation of 18 U.S.C. § 2251(a), he shall forfeit all property used.",
    ],
)
def test_an_earlier_conviction_is_not_a_charge(sentence):
    facts = read("indictment", CAPTION + "COUNT ONE\nThe defendant enticed a minor in violation of 18 U.S.C. § 2422(b).\n" + sentence)
    assert values(facts, "charge") == [{"statute": "18 U.S.C. 2422(b)", "offense": "coercion and enticement of a minor"}]


@pytest.mark.parametrize(
    "count",
    [
        "The defendant, having been convicted of a sex offense, did knowingly produce images, in violation of 18 U.S.C. § 2251(a).",
        "He had one prior conviction. All in violation of 18 U.S.C. § 2251(a).",
    ],
)
def test_a_count_that_opens_with_an_earlier_conviction_is_a_charge(count):
    assert [v["statute"] for v in values(read("indictment", CAPTION + "COUNT ONE\n" + count), "charge")] == ["18 U.S.C. 2251(a)"]


@pytest.mark.parametrize(
    "rest",
    [
        "The United States will move to dismiss Count One, production in violation of 18 U.S.C. § 2251(a).",
        "Count One, production in violation of 18 U.S.C. § 2251(a), will be dismissed at sentencing.",
        "On May 2, 2023, a grand jury returned an indictment charging production in violation of 18 U.S.C. § 2251(a).",
    ],
)
def test_a_count_that_is_dismissed_is_not_pleaded(rest):
    facts = read("plea_agreement", CAPTION + "The defendant agrees to plead guilty to Count Two, possession in violation of 18 U.S.C. § 2252A(a)(5)(B). " + rest)
    assert [v["statute"] for v in values(facts, "plea")] == ["18 U.S.C. 2252A(a)(5)(B)"]


@pytest.mark.parametrize(
    "text, standing",
    [
        ("Your affiant is a special agent. Minor Victim 1 was 13 years old.", "SWORN_AFFIDAVIT"),
        ("Had this matter gone to trial, the United States would show that Minor Victim 1 was 13 years old. There was probable cause.", "ADMITTED"),
        ("Minor Victim 1 was 13 years old.", "ADMITTED"),
    ],
)
def test_an_agents_statement_of_facts_is_sworn_and_not_admitted(text, standing):
    assert {f.standing for f in read("statement_of_facts", text)} == {standing}


# --- victims, platforms, conduct ------------------------------------------------------------------


def test_victim_ages_leave_out_the_law_the_persona_and_the_files():
    facts = read(
        "complaint",
        "Minor Victim 1 was 13 years old when the messages began. The law protects a child under 16 years old.\n\n"
        "The undercover officer said she was a 12-year-old girl. One video depicted a girl approximately 8 years old.\n\n"
        "The defendant has been a teacher for 9 years.\n",
    )
    assert values(facts, "victim_age") == [{"age": 13, "who": "child"}, {"age": 12, "who": "persona"}, {"age": 8, "who": "in_material"}]
    case = read_case(record(filing("complaint", "Minor Victim 1 was 13 years old. The undercover officer said she was a 12-year-old girl.")))
    assert case["extracted_features"]["case_demographics"]["ages"] == [13]
    assert case["victim_count"] == 1


@pytest.mark.parametrize(
    "sentence, who",
    [
        ("The defendant induced a thirteen year-old MINOR VICTIM 1 to make a video depicting herself.", "child"),  # the filing knows this child
        ("Minor Victim 2, a boy he knew to be approximately 13 years old, sent an image.", "child"),
        ("He sent another user a video file at 05:03:42 of a five- to 13-year-old male.", "in_material"),
        ("The images were of a girl who appeared to be 13 years old.", "in_material"),
        ("An adult is seen in the video with a child 13 years old.", "in_material"),
        ("The child is 13 years old, based on the size of the child.", "in_material"),
    ],
)
def test_a_child_in_a_file_is_not_a_victim_the_filing_knows(sentence, who):
    assert {"age": 13, "who": who} in values(read("complaint", sentence), "victim_age")


@pytest.mark.parametrize(
    "sentence, labels",
    [
        ("Minor Victim 1 and MV2 spoke to Victim A that day.", ["minor victim 1", "minor victim 2", "minor victim A"]),
        ("He enticed a minor 2. To engage in conduct.", []),  # an item of a list
        ("The recording was clear for Minor Victim 75%-93% of the time.", []),
        ("He sent the minor victim a video.", []),
    ],
)
def test_victim_labels(sentence, labels):
    assert [value["label"] for value in values(read("complaint", sentence), "victim")] == labels


def test_platform_in_a_definition_is_not_a_platform_in_the_case():
    facts = read("complaint", "Kik is a messaging application owned by a company in Canada.\n\nSworn to before me by FaceTime on May 3, 2021.\n\nThe defendant wrote to Minor Victim 1 on Snapchat every day.\n")
    assert [v["name"] for v in values(facts, "platform")] == ["Snapchat"]


@pytest.mark.parametrize(
    "sentence, conduct",
    [
        ("The defendant threatened to send the photos to her school.", ["threat_to_expose"]),
        ("The defendant asked Minor Victim 1 to send nude photos.", ["asked_for_images"]),
        ("The defendant drove from Ohio to meet Minor Victim 1.", ["traveled_to_meet"]),
        ("An undercover officer was posing as a 15-year-old girl.", []),
        ("When asked about the nude image, he said nothing.", []),
        ("The minor traveled alone to the United States to meet an aunt.", []),
        ("The defendant pretended to be a teenage girl.", ["pretended_to_be_someone_else"]),
        ("Offenders often threaten to send the photos to a school.", []),
        ("The defendant did persuade, induce, entice, and coerce a minor to engage in sexually explicit conduct.", []),
    ],
)
def test_conduct(sentence, conduct):
    charged = filing("indictment", INDICTMENT)
    facts = F.read_facts(record(charged, filing("statement_of_facts", sentence)))
    assert [v["what"] for v in values(facts, "conduct")] == conduct


def test_conduct_is_read_only_in_child_exploitation_cases():
    fraud = filing("indictment", CAPTION + "COUNT ONE\nThe defendant sent false invoices in violation of 18 U.S.C. § 1343.\n")
    story = filing("statement_of_facts", "The defendant threatened to send the photos to her employer.")
    assert values(F.read_facts(record(fraud, story)), "conduct") == []


def test_an_advocates_argument_does_not_become_a_case_value():
    text = "The defendant threatened to send the photos to her school. Minor Victim 1 was 14 years old. They spoke on Snapchat."
    charged = filing("indictment", INDICTMENT)
    told = read_case(record(charged, filing("statement_of_facts", text)))
    argued = read_case(record(charged, filing("sentencing_memorandum", text)))
    assert (told["platforms_used"], told["conduct"], "sextortion" in told["case_topics"]) == (["Snapchat"], ["threat_to_expose"], True)
    assert (argued["platforms_used"], argued["conduct"], "sextortion" in argued["case_topics"]) == ([], [], False)
    assert argued["extracted_features"]["case_demographics"] is None
    assert {f["standing"] for f in argued["facts"] if f["filing_id"] == "sentencing_memorandum"} == {"ADVOCACY"}


def test_a_threat_is_sextortion_only_beside_a_child_offense():
    threat = "COUNT ONE\nThe defendant sent a threat in violation of 18 U.S.C. § 875(d).\n"
    enticing = "COUNT TWO\nThe defendant enticed a minor in violation of 18 U.S.C. § 2422(b).\n"
    assert read_case(record(filing("indictment", CAPTION + threat)))["case_topics"] == []
    assert read_case(record(filing("indictment", CAPTION + threat + enticing)))["case_topics"] == ["sextortion"]


# --- the settled case ---------------------------------------------------------------------------------


def test_case_has_the_shape_of_a_press_case():
    case = read_case(record(filing("indictment", INDICTMENT, FORFEITURE), judgment("240 months")))
    features = case["extracted_features"]
    assert case["case_topics"] == []  # the court convicted of enticement, not of the files also charged
    assert features["prosecution_outcome"] == {
        "charges": [{"count": None, "charge": "coercion and enticement of a minor"}],  # the judgment does not number it
        "booking_status": "sentenced",
        "sentences": ["240 months", "120 months supervised release"],
    }
    assert features["offense_dates"] == {"start": "2020-05", "end": "2021-06"}
    assert features["date_range"] is None  # these filings carry no date
    assert features["legal_context"]["federal_districts"] == ["Western District of Texas"]
    assert features["legal_context"]["statutes"] == ["18 U.S.C. 2252A(a)(2)(A)", "18 U.S.C. 2422(b)"]


def test_the_older_wording_of_a_date():
    text = CAPTION + "COUNT ONE\nOn or about the 11th day of May, 2021, in the Western District of Texas, the defendant did knowingly entice a minor.\n"
    assert values(read("indictment", text), "offense_date") == [{"start": "2021-05-11", "end": "2021-05-11"}]


STEPS = [
    ("On May 4, 2021, agents executed a search warrant at his home.", {"what": "search_warrant"}),
    ("The affiant obtained search warrants for both accounts.", {"what": "search_warrant"}),
    ("A forensic examination of the phone revealed 70 images.", {"what": "forensic_exam"}),
    ("Officers seized his laptop that day.", {"what": "device_seizure", "device": "laptop"}),
    ("The CyberTip was submitted to NCMEC by Kik on May 1, 2021.", {"what": "cybertip_reporter", "name": "Kik"}),
]


@pytest.mark.parametrize("said, value", STEPS)
def test_steps_of_the_investigation(said, value):
    assert value in [f.value for f in F.read_steps({**filing("complaint", said), "standing": "SWORN_AFFIDAVIT"})]


@pytest.mark.parametrize("said", [
    "I make this affidavit in support of a search warrant issued to search his home.",
    "Agents wrote an application for a search warrant to seize the phone.",
    "This affidavit is submitted for the limited purpose of securing a search warrant.",
    "I have participated in the execution of numerous search warrants and seized computers.",
    "Based on my training and experience, a search warrant executed on a home finds devices.",
    "His property was subject to search, with or without a search warrant, by any officer.",
    "A forensic examination may recover files that were deleted.",
    "C. FORENSIC ANALYSIS\n21. ",
    "A search warrant is a court order.",
    "The CyberTip was submitted to NCMEC by a social media company on May 1, 2021.",
])
def test_a_step_that_was_not_taken_in_this_case_is_not_read(said):
    assert F.read_steps({**filing("complaint", said), "standing": "SWORN_AFFIDAVIT"}) == []


def test_a_judgment_states_no_step():
    assert F.read_steps({**filing("judgment", STEPS[0][0]), "standing": "JUDICIAL_FINDING"}) == []


def test_steps_fill_the_fields_a_press_case_has():
    text = " ".join(said for said, _ in STEPS) + " An undercover officer wrote to him."
    features = read_case(record(filing("complaint", CAPTION + text)))["extracted_features"]
    assert features["investigation_types"] == ["cybertip", "undercover"]
    assert features["investigative_steps"] == {"search_warrant": True, "device_seizure": True, "forensic_exam": True, "devices": ["laptop"]}
    assert features["cybertip_reporter"] == {"kind": "esp", "esps": ["Kik"], "category": None}
    argued = read_case(record(filing("sentencing_memorandum", CAPTION + text)))["extracted_features"]
    assert (argued["investigation_types"], argued["investigative_steps"], argued["cybertip_reporter"]) == ([], None, None)


def test_what_the_filings_call_the_material_is_counted():
    case = read_case(record(
        filing("indictment", CAPTION + "possession of child pornography, and child pornography"),
        filing("complaint", CAPTION + "child sexual abuse material (CSAM)", "child pornography", entry=2),
    ))
    assert case["extracted_features"]["wording"] == {"child_pornography": {"filings": 2, "mentions": 3}, "csam": {"filings": 1, "mentions": 2}}


def test_a_count_carries_the_platform_it_names():
    text = (
        CAPTION + "COUNT ONE\nThe defendant enticed Minor Victim 1 on Snapchat, in violation of 18 U.S.C. § 2422(b).\n"
        "COUNTS TWO THROUGH THREE\nThe defendant enticed a minor on Discord, in violation of 18 U.S.C. § 2422(b).\n"
    )
    more = "He wrote on Discord again.\nFORFEITURE ALLEGATION\nThe Kik account of the defendant.\n"
    found = {(f.value["name"], f.count) for f in read("indictment", text, more) if f.field == "platform"}
    assert found == {("Snapchat", 1), ("Discord", 2), ("Discord", 3), ("Kik", None)}
    assert {f.count for f in read("indictment", text) if f.field == "victim"} == {None}  # a count does not say which child
    assert {f.count for f in read("statement_of_facts", text)} == {None}  # only a charging document has counts


def test_a_count_that_runs_onto_the_next_page_still_carries_its_platform():
    facts = read("indictment", CAPTION + "COUNT ONE\nThe defendant enticed a minor, in violation of 18 U.S.C. § 2422(b).\n", "He wrote to her on Snapchat.")
    assert {f.count for f in facts if f.field == "platform"} == {1}


@pytest.mark.parametrize("label", ["Minor Victim 1", "MINOR VICTIM 1", "Minor Victim-1", "Victim A", "Victim E.", "Jane Doe 2", "MV3", "Minor 1", "Child E", "Minor #2"])
def test_what_a_filing_calls_a_child_is_counted_and_never_kept(label):
    case = read_case(record(filing("complaint", CAPTION + f"The defendant wrote to {label} on Snapchat, and the child {label} was 13 years old.")))
    assert case["victim_count"] in (1, None) and case["extracted_features"]["case_demographics"]["ages"] == [13]
    assert "victim" not in {f["field"] for f in case["facts"]}
    kept = " ".join(f["snippet"] for f in case["facts"] if f["field"] in ("platform", "victim_age"))
    assert "Snapchat" in kept and "13 years old" in kept and not re.search(re.escape(label.rstrip(".")), kept, re.I)


@pytest.mark.parametrize("said", ["He asked Minor 2 to send him more.", "Two 13-year-old girls (Minor 2 and Minor 3) wrote to him.", "The boy (now identified as V1) is safe.", "He sent photos of V12."])
def test_a_label_before_another_word_is_not_kept(said):
    kept = Snippets({"filings": [filing("complaint", said)]}).mask(said)
    assert not re.search(r"Minor \d|V\d", kept) and WITHHELD in kept


@pytest.mark.parametrize("text", ["He wrote to a minor 14 years old.", "He met a girl 12 to 14 years old.", "The victim was a child 9 months ago.", "Enticement of a Minor 18 U.S.C. § 2422(b)", "He met a Child 12 to 14 years old."])
def test_an_age_beside_the_word_child_is_kept(text):
    assert masker(text).mask(text) == text


@pytest.mark.parametrize("text", ["On that day Quillon B. Marden wrote.", "On that day Q. Marden wrote.", "The child E. was there.", "On that day E., the child, wrote.", "He is also known as W. and others."])
def test_an_initial_goes_with_the_name(text):
    assert not re.search(r"\b[A-Z]\.", masker(text).mask(text))


def test_the_letters_of_a_citation_stay_when_a_defendant_has_a_middle_initial():
    text = CAPTION.replace("QUILLON", "QUILLON S.") + "He is charged in violation of 18 U.S.C. § 2251(a).\nB. Background of the case."
    assert "18 U.S.C. § 2251(a)" in masker(text).mask(text) and "B. Background" in masker(text).mask(text)


def test_a_child_named_two_ways_is_one_victim():
    filings = [filing("complaint", "Minor Victim 1 and Minor Victim 2 spoke to Victim A that day."), filing("indictment", "Jane Doe 1 was enticed.")]
    assert read_case(record(*filings))["victim_count"] == 2


def test_a_sentence_dated_in_may_is_read():
    for month in ("May 3, 2021", "May of 2021", "June 3, 2021"):
        assert values(read("complaint", f"On {month}, the defendant wrote to her on Snapchat."), "platform") == [{"name": "Snapchat"}], month
    assert not values(read("complaint", "A user may write to others on Snapchat."), "platform")


def test_superseding_indictment_does_not_double_the_counts():
    case = read_case(record(filing("indictment", INDICTMENT), filing("superseding_indictment", INDICTMENT, entry=9)))
    assert [c["count"] for c in case["extracted_features"]["prosecution_outcome"]["charges"]] == [1, 1]


# --- snippets -------------------------------------------------------------------------------------------


def masker(*texts):
    return Snippets(record(filing("complaint", CAPTION + "\n".join(texts))))


@pytest.mark.parametrize(
    "text, secret",
    [
        ("On that day Marden wrote to the child.", "Marden"),
        ("On that day MARDEN wrote to the child.", "MARDEN"),
        ("The child told Brindlewick about it.", "Brindlewick"),
        ("Special Agent Tolliver Quist opened the file.", "Quist"),
        ("Hope said she was afraid. Later Hope called. The mother of Hope came.", "Hope"),
        ("He used the username sunnyday to write.", "sunnyday"),
        ("He wrote from sunny_day99 to her.", "sunny_day99"),
        ("He wrote from marden@example.com to her.", "example"),
        ("He called 555-010-0199 at noon.", "0199"),
        ("They met at 41 Larkspur Lane at noon.", "Larkspur"),
        ("He sent the case 1:20-cr-00000-ABC along.", "00000"),
        ("He was sentenced in County District Court, CR-2016-18, before.", "2016"),
        ("The earlier case was 20-cr-00417 in Austin.", "00417"),
        ('She was known as "Bee" online.', "Bee"),
        ("He told her, “the red bicycle is behind the old barn again” that day.", "bicycle"),
        ("He told her, “the red bicycle is behind the old barn", "bicycle"),  # the snippet ends inside the quotation
        ("bicycle is behind the old barn,” he told her that day.", "bicycle"),  # and begins inside one
        ('He told her "the red bicycle is behind the old barn again" that day.', "bicycle"),
        ("SUBJECT: did you see the red bicycle OCE: yes", "bicycle"),
        ("The picture showed her naked.", "naked"),
        ("CHILD: please dont post it", "please"),
        ("He wrote as smallgrayfox to the child.", "smallgrayfox"),  # a handle in small letters
        ("He called smallgrayfox. Smallgrayfox answered.", "Smallgrayfox"),
    ],
)
def test_snippet_withholds(text, secret):
    masked = masker(text).mask(text)
    assert secret not in masked and WITHHELD in masked


def test_snippet_keeps_the_words_that_explain_the_value():
    text = "In the Western District of Texas, the Defendant threatened Minor Victim 1 on Snapchat, in violation of 18 U.S.C. § 2251(a)."
    assert masker(text).mask(text) == text.replace("Minor Victim 1", WITHHELD)


@pytest.mark.parametrize("text", ["(Receipt of Child Pornography) (Possession with Intent to Distribute)", "The Forensic analysis covered Sexually Explicit Images."])
def test_snippet_keeps_ordinary_words_a_title_capitalizes(text):
    assert masker(text).mask(text) == text


def test_a_snippet_from_the_middle_of_a_long_message_shows_nothing_of_it():
    message = "“" + "the gate by the river is open again " * 6 + "on Snapchat " + "and the bridge is closed for the winter " * 6 + "”"
    made = masker("He wrote to her:\n\n" + message + "\n\nThe platform was Snapchat.")
    page = CAPTION + "He wrote to her:\n\n" + message
    at = page.index("Snapchat")
    assert made.around("complaint", 1, at, at + 8) == f"{WITHHELD} Snapchat {WITHHELD}"
    assert made.around("complaint", 1, at, at + 8, quoted=False) == WITHHELD


def test_a_conversation_on_the_page_is_withheld_where_the_snippet_shows_one_turn():
    page = CAPTION + "SUBJECT: " + "the gate by the river is open again " * 4 + "on Snapchat " + "and closed later " * 8 + "\nCHILD: the bridge\n"
    at = page.index("Snapchat")
    assert Snippets(record(filing("complaint", page))).around("complaint", 1, at, at + 8) == f"{WITHHELD} Snapchat {WITHHELD}"


def test_the_words_of_an_act_are_not_kept_from_a_quotation():
    said = "He wrote to the child: “ok last chance, i will post your pictures on the school page unless you do it”"
    case = read_case(record(filing("indictment", INDICTMENT), filing("statement_of_facts", said)))
    [threat] = [f for f in case["facts"] if f["field"] == "conduct"]
    assert threat["value"] == {"what": "threat_to_expose"} and "pictures" not in threat["snippet"] and "school" not in threat["snippet"]


def test_a_passage_that_describes_the_abuse_keeps_only_its_value():
    text = "On Snapchat he sent files named naked, topless and nude by the river."
    at = text.index("Snapchat")
    assert masker(text).mask(text, value=(at, at + 8)) == f"{WITHHELD} Snapchat {WITHHELD}"


def test_a_value_inside_a_quotation_is_all_that_is_kept_of_it():
    text = "He wrote, “meet me on Snapchat behind the barn” that day."
    made = masker(text)
    at = text.index("Snapchat")
    assert made.mask(text, value=(at, at + 8)) == f"He wrote, {WITHHELD} Snapchat {WITHHELD} that day."


@pytest.mark.parametrize("text", ["the Federal Bureau of Investigation (“FBI”) searched", 'images of "child pornography" were found', "COUNT 2: the defendant received images."])
def test_snippet_keeps_quoted_legal_words_and_headings(text):
    assert masker(text).mask(text) == text


def test_snippet_withholds_a_defendant_whose_name_is_a_word():
    text = "The young child was young. Young wrote to the young child."
    made = Snippets(record(filing("complaint", CAPTION.replace("MARDEN", "YOUNG") + text)))
    assert "Young" not in made.mask(text)


def test_stored_case_holds_no_page_text():
    page = "The defendant wrote to Minor Victim 1 on Snapchat. " + "Unrelated words fill this page. " * 60 + "The last line is far from any value."
    case = read_case(record(filing("statement_of_facts", page)))
    stored = json.dumps(case)
    assert "last line" not in stored and "pages" not in case["filings"][0]
    assert case["facts"] and all(len(f["snippet"]) < 400 for f in case["facts"])


def test_repeated_value_is_stored_once_per_filing():
    case = read_case(record(filing("statement_of_facts", "He wrote on Snapchat.", "He wrote on Snapchat again.")))
    assert [(f["field"], f["page"]) for f in case["facts"]] == [("platform", 1)]


# --- through the pipeline ------------------------------------------------------------------------------------


def test_pipeline_returns_a_read_case(tmp_path: Path):
    assert F.STANDING.keys() >= {"judgment", "docket"}
    made = pymupdf.open()
    for number, text in enumerate((INDICTMENT, FORFEITURE), 1):
        made.new_page().insert_textbox((50, 50, 560, 780), f"Case 2:20-cr-00000-ABC   Document 1   Filed 01/02/20   Page {number} of 2\n{text}", fontsize=9)
    path = tmp_path / "pacer_made_case_001_indictment.pdf"
    made.save(path)
    (case,) = pipeline.process(str(path))
    assert case["id"] == "pacer_made_case_001" and case["document_kind"] == "pacer"
    assert case["case_topics"] == ["csam", "distribution"]
    assert "MARDEN" not in json.dumps(case) and "00000" not in json.dumps(case)
    assert pacer.SOURCE == case["source"]
