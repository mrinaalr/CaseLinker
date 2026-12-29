"""Stanza's entity finder, given its work in batches it can finish quickly.

Stanza reads a batch one character at a time, until its longest sentence ends. A short
sentence next to a long one costs as much as the long one. Here sentences of similar
length go together, and a sentence that repeats, such as the closing paragraph of a
press release, is read once. The entities are the ones ``stanza.Pipeline.bulk_process``
returns.
"""

from __future__ import annotations

import os
from typing import Any, Iterator, List

# One batch: this many sentences, or this many characters counting the padding.
_BATCH_SENTENCES = 256
_BATCH_CHARACTERS = 64_000


def device() -> str:
    """The device in ``STANZA_DEVICE``, else a GPU when there is one, else the CPU."""
    import torch

    chosen = os.environ.get("STANZA_DEVICE", "").strip()
    if chosen:
        return chosen
    if torch.cuda.is_available():
        return "cuda"
    return "mps" if torch.backends.mps.is_available() else "cpu"


def _length(sentence: Any) -> int:
    return sum(len(token.text) + 1 for token in sentence.tokens)


def batches(sentences: List[Any]) -> Iterator[List[Any]]:
    """Longest sentences first, so each batch holds sentences of similar length."""
    batch: List[Any] = []
    longest = 0
    for sentence in sorted(sentences, key=_length, reverse=True):
        if batch and (len(batch) == _BATCH_SENTENCES or (len(batch) + 1) * longest > _BATCH_CHARACTERS):
            yield batch
            batch = []
        if not batch:
            longest = _length(sentence)
        batch.append(sentence)
    if batch:
        yield batch


class StanzaBatches:
    """Stands in for ``stanza.Pipeline``: call it with one text, or ``bulk_process`` a list."""

    def __init__(self) -> None:
        import stanza

        where = device()
        # Use the models on disk without asking the internet for a newer list, so an offline
        # run works. Missing models are still downloaded. Stanza keeps a folder per version.
        self._pipeline = stanza.Pipeline(
            "en",
            processors="tokenize,ner",
            device=where,
            ner_batch_size=_BATCH_SENTENCES,
            download_method=stanza.DownloadMethod.REUSE_RESOURCES,
        )
        self._before = [step for name, step in self._pipeline.processors.items() if name != "ner"]
        self._ner = self._pipeline.processors["ner"]
        if where == "mps":
            # Splitting text into sentences is faster on the CPU of a Mac.
            splitter = stanza.Pipeline("en", processors="tokenize", device="cpu", download_method=None)
            self._before = list(splitter.processors.values())

    @property
    def model(self) -> str:
        """The Stanza version and the model files. Saved results are valid for this only."""
        import stanza

        files = [self._pipeline.processors["tokenize"].config["model_path"], *self._ner.config["model_path"]]
        return " ".join([stanza.__version__, *(f"{os.path.basename(f)}:{os.path.getsize(f)}" for f in files)])

    def __call__(self, text: str) -> Any:
        return self.bulk_process([text])[0]

    def bulk_process(self, texts: List[str]) -> List[Any]:
        from stanza.models.common.doc import Document

        documents = [Document([], text=text) for text in texts]
        for step in self._before:
            documents = step.bulk_process(documents)

        first = {}  # words of a sentence -> the first sentence with those words
        for document in documents:
            for sentence in document.sentences:
                first.setdefault(tuple(token.text for token in sentence.tokens), sentence)
        for batch in batches(list(first.values())):
            together = Document([])
            together.sentences = batch
            together.num_tokens = sum(len(sentence.tokens) for sentence in batch)
            self._ner.process(together)

        for document in documents:
            for sentence in document.sentences:
                same = first[tuple(token.text for token in sentence.tokens)]
                if same is not sentence:
                    for token, read in zip(sentence.tokens, same.tokens):
                        token.ner = read.ner
            document.build_ents()
        return documents
