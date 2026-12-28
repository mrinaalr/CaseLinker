"""Sentences go to Stanza sorted by length and once each, and the entities stay the same (#208)."""

import pytest

pytest.importorskip("stanza")

from stanza.models.common.doc import Document  # noqa: E402

from caselinker.processing.ml import stanza_batches  # noqa: E402
from caselinker.processing.ml.stanza_batches import StanzaBatches, batches  # noqa: E402

CLOSING = "The case was brought as part of Project Safe Childhood ."


class Splitter:
    """One sentence per line, one token per word."""

    def bulk_process(self, documents):
        split = []
        for document in documents:
            sentences, at = [], 0
            for line in document.text.split("\n"):
                tokens = []
                for word in line.split(" "):
                    tokens.append({"id": (len(tokens) + 1,), "text": word, "start_char": at, "end_char": at + len(word)})
                    at += len(word) + 1
                sentences.append(tokens)
            split.append(Document(sentences, text=document.text))
        return split


class Names:
    """Every capitalized word is a person. Remembers the sentences of each batch."""

    def __init__(self):
        self.read = []

    def process(self, document):
        self.read.append([" ".join(token.text for token in sentence.tokens) for sentence in document.sentences])
        for sentence in document.sentences:
            for token in sentence.tokens:
                token.ner = "S-PERSON" if token.text[:1].isupper() else "O"


def test_a_repeated_sentence_is_read_once_and_found_in_every_text():
    stanza = StanzaBatches.__new__(StanzaBatches)  # skip __init__, so no model download
    stanza._before, stanza._ner = [Splitter()], Names()
    texts = [f"Avery pleaded guilty .\n{CLOSING}", f"{CLOSING}\nthen Blake was sentenced to ten years ."]
    documents = stanza.bulk_process(texts)

    read = [sentence for batch in stanza._ner.read for sentence in batch]
    assert sorted(read) == sorted(["Avery pleaded guilty .", CLOSING, "then Blake was sentenced to ten years ."])
    closing = ["The", "Project", "Safe", "Childhood"]
    assert [[ent.text for ent in document.ents] for document in documents] == [["Avery", *closing], [*closing, "Blake"]]
    for text, document in zip(texts, documents):
        assert all(text[ent.start_char : ent.end_char] == ent.text for ent in document.ents)


def test_every_sentence_is_in_one_batch_and_no_batch_is_too_big(monkeypatch):
    monkeypatch.setattr(stanza_batches, "_BATCH_SENTENCES", 4)
    monkeypatch.setattr(stanza_batches, "_BATCH_CHARACTERS", 60)
    text = "\n".join("x" * length for length in (90, 3, 25, 8, 14, 2, 2, 2, 2, 2, 30))
    sentences = Splitter().bulk_process([Document([], text=text)])[0].sentences
    found = [[len(sentence.text) for sentence in batch] for batch in batches(sentences)]
    assert found == [[90], [30], [25, 14], [8, 3, 2, 2], [2, 2, 2]]


def test_the_entities_are_the_ones_stanza_finds():
    import stanza

    try:
        ours = StanzaBatches()
    except Exception as exc:
        pytest.skip(f"Stanza models are not available: {exc}")
    texts = [
        "Avery Jones, 34, of Columbus, Ohio, was sentenced on March 3, 2021 to 12 years in federal prison. "
        "The FBI and the Ohio Attorney General's Office investigated.\n\nThis case was brought as part of Project Safe Childhood.",
        "On Tuesday a judge in Salt Lake City sentenced Blake Smith.\n\nThis case was brought as part of Project Safe Childhood.",
        "Three people were arrested.",
    ]
    plain = stanza.Pipeline("en", processors="tokenize,ner", device="cpu", download_method=None)

    def entities(document):
        return [(ent.text, ent.type, ent.start_char, ent.end_char) for ent in document.ents]

    found = [entities(document) for document in ours.bulk_process(texts)]
    assert found == [entities(document) for document in plain.bulk_process(texts)]
    assert entities(ours(texts[0])) == entities(plain(texts[0]))
    assert ("Columbus", "GPE", 20, 28) in found[0]
