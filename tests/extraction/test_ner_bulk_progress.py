"""Bulk Stanza NER reports its progress after every chunk."""

from types import SimpleNamespace

from caselinker.processing.ml.ner_extraction import NERExtractor


def fake_bulk_process(chunk):
    """Stand-in for Stanza: the whole text is one place."""
    docs = []
    for text in chunk:
        place = SimpleNamespace(text=text, type="GPE", start_char=0, end_char=len(text))
        docs.append(SimpleNamespace(ents=[place]))
    return docs


def make_extractor():
    ner = NERExtractor.__new__(NERExtractor)  # skip __init__, so no model download
    ner.backend = "stanza"
    ner._stanza_use_bulk = True
    ner._stanza_batch_size = 2
    ner.stanza_pipeline = SimpleNamespace(bulk_process=fake_bulk_process)
    return ner


def test_bulk_reports_progress_after_each_chunk():
    texts = ["Texas", "Ohio", "Utah", "Iowa", "Maine"]
    beeps = []

    with_bell = make_extractor().extract_entities_bulk(texts, on_progress=beeps.append)
    without_bell = make_extractor().extract_entities_bulk(texts)

    assert beeps == [2,2,1]
    assert sum(beeps) == len(texts)
    assert with_bell == without_bell
    assert [e["locations"] for e in with_bell] == [[t] for t in texts]