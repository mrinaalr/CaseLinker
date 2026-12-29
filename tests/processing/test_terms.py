"""What we call the material, and the count of what documents call it."""

import pytest

from caselinker.processing.terms import csam, wording


@pytest.mark.parametrize("text, said", [
    ("possession of child pornography", "possession of CSAM"),
    ("Child Porn possession", "CSAM possession"),
    ("receipt of child pornographic material", "receipt of CSAM"),
    ("two counts of child  pornography charges", "two counts of CSAM charges"),
    ("adult pornography", "adult pornography"),
    ("a child pornographer", "a child pornographer"),
])
def test_csam_in_place_of_the_words_of_a_statute(text, said):
    assert csam(text) == said


@pytest.mark.parametrize("text, counts", [
    ("Possession of child pornography. He had child porn and CSAM.", {"child_pornography": 2, "csam": 1}),
    ("child sexual abuse material (CSAM)", {"csam": 2}),
    ("child\nsexual abuse\nmaterial", {"csam": 1}),
    ("CSEM and child sexual exploitation material", {"exploitation_material": 2}),
    ("images of child sexual abuse, and child abuse images", {"abuse_images": 2}),
    ("a visual depiction of a minor engaging in sexually explicit conduct", {"sexually_explicit": 1}),
    ("sexually explicit images of the young child", {"sexually_explicit": 1}),
    ("sexually explicit messages about adult pornography", {}),
    ("child sexual abuse", {}),  # the act, not the material
    ("", {}),
])
def test_the_words_a_document_uses_are_counted(text, counts):
    assert wording(text) == counts
