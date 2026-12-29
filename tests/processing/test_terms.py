import pytest

from caselinker.processing.terms import csam


@pytest.mark.parametrize("text, said", [
    ("possession of child pornography", "possession of CSAM"),
    ("Child Porn possession", "CSAM possession"),
    ("receipt of child pornographic material", "receipt of CSAM"),
    ("two counts of child  pornography charges", "two counts of CSAM charges"),
    ("adult pornography", "adult pornography"),
    ("child pornographer", "child pornographer"),
])
def test_csam_in_place_of_the_words_of_a_statute(text, said):
    assert csam(text) == said
