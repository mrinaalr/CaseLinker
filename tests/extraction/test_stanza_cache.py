"""Stanza reads a text once; later runs use the saved result (#208)."""

from types import SimpleNamespace

import pytest

from caselinker.processing.ml.ner_extraction import NERExtractor
from caselinker.processing.ml.stanza_cache import StanzaCache, cache_path

TEXTS = ["Ohio man sentenced", "Utah woman charged", "Ohio man sentenced"]


class FakeStanza:
    """The first word of every text is a place. Remembers which texts it read."""

    def __init__(self):
        self.read = []

    def bulk_process(self, texts):
        self.read.append(list(texts))
        ends = [text.index(" ") for text in texts]
        return [
            SimpleNamespace(ents=[SimpleNamespace(text=text[:end], type="GPE", start_char=0, end_char=end)])
            for text, end in zip(texts, ends)
        ]


def extract(texts, path, model="stanza 1"):
    ner = NERExtractor.__new__(NERExtractor)  # skip __init__, so no model download
    ner.backend, ner._stanza_use_bulk, ner._stanza_batch_size = "stanza", True, 64
    ner.stanza_pipeline = FakeStanza()
    cache = StanzaCache(str(path), model)
    try:
        return ner.extract_entities_bulk(texts, cache=cache), ner.stanza_pipeline.read
    finally:
        cache.close()


def test_a_second_run_does_not_call_stanza(tmp_path):
    first, read = extract(TEXTS, tmp_path / "saved.db")
    assert read == [TEXTS[:2]]  # the text that appears twice is read once
    assert [case["locations"] for case in first] == [["Ohio"], ["Utah"], ["Ohio"]]

    second, read = extract(TEXTS, tmp_path / "saved.db")
    assert read == []
    assert second == first


def test_a_changed_text_or_a_new_stanza_is_read_again(tmp_path):
    extract(TEXTS, tmp_path / "saved.db")
    changed = TEXTS[0] + "."
    assert extract([changed, TEXTS[1]], tmp_path / "saved.db")[1] == [[changed]]
    assert extract(TEXTS, tmp_path / "saved.db", model="stanza 2")[1] == [TEXTS[:2]]


@pytest.mark.parametrize("damage", ["file", "row"])
def test_a_damaged_cache_does_not_stop_the_run(tmp_path, damage):
    path = tmp_path / "saved.db"
    expected, _ = extract(TEXTS, path)
    if damage == "file":
        path.write_bytes(b"not a database" * 1000)
    else:
        cache = StanzaCache(str(path), "stanza 1")
        cache._conn.execute("UPDATE stanza_cache SET entities_json = '[[1'")
        cache._conn.commit()
        cache.close()
    found, read = extract(TEXTS, path)
    assert found == expected
    assert read == [TEXTS[:2]]


def test_the_file_holds_no_words_from_the_text(tmp_path):
    extract(TEXTS, tmp_path / "saved.db")
    saved = (tmp_path / "saved.db").read_bytes()
    assert b"GPE" in saved
    assert not any(word.encode() in saved for text in TEXTS for word in text.split())


def test_the_cache_can_be_moved_or_turned_off(monkeypatch):
    monkeypatch.delenv("CASELINKER_STANZA_CACHE", raising=False)
    assert cache_path().endswith("stanza_cache.db")
    monkeypatch.setenv("CASELINKER_STANZA_CACHE", "/elsewhere/saved.db")
    assert cache_path() == "/elsewhere/saved.db"
    monkeypatch.setenv("CASELINKER_STANZA_CACHE", "0")
    assert cache_path() is None
