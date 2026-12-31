"""The table of press release sources, ``data/sources.toml``.

Everything that needs a list of sources reads it from here: which source a PDF belongs to, how it is
split, the agency's link, state and country, and the cards on the Sources page.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from caselinker.resources import packaged_dir

SAMPLE_CHARS = 5000


@dataclass(frozen=True)
class Source:
    label: str
    name: str
    country: str
    files: tuple[frozenset[str], ...]
    state: str | None = None
    federal: bool = False
    web: tuple[tuple[re.Pattern[str], re.Pattern[str] | None, re.Pattern[str] | None], ...] = ()
    link: str | None = None
    split: str = "news"
    pdfs: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()
    counts_as: str | None = None
    page: dict[str, Any] | None = field(default=None, hash=False, compare=False)

    @property
    def id_prefix(self) -> str:
        return self.label.lower().replace(" ", "_").replace("-", "_")


def _words(name: str) -> set[str]:
    return set(re.findall(r"[a-z]+", name.lower()))


def _pattern(text: str | None) -> re.Pattern[str] | None:
    return re.compile(text, re.IGNORECASE) if text else None


def _source(row: dict[str, Any]) -> Source:
    row = dict(row)
    row["files"] = tuple(frozenset(rule.split()) for rule in row["files"])
    row["web"] = tuple(
        (_pattern(rule["site"]), _pattern(rule.get("about")), _pattern(rule.get("unless")))
        for rule in row.get("web", ())
    )
    for key in ("pdfs", "aliases"):
        row[key] = tuple(row.get(key, ()))
    return Source(**row)


@lru_cache(maxsize=1)
def all_sources() -> tuple[Source, ...]:
    data = packaged_dir("caselinker.data", Path(__file__).resolve().parents[1] / "data")
    with (data / "sources.toml").open("rb") as handle:
        return tuple(_source(row) for row in tomllib.load(handle)["source"])


@lru_cache(maxsize=1)
def _by_label() -> dict[str, Source]:
    return {spelling.upper(): s for s in all_sources() for spelling in (s.label, *s.aliases)}


def find_source(label: str | None) -> Source | None:
    """The source with this label, in any case and with ``_`` or a space."""
    return _by_label().get((label or "").strip().upper().replace("_", " "))


def detect_source(text: str, filename: str) -> str | None:
    """The label of the first source whose PDF name, or else whose text, matches."""
    words = _words(Path(filename).stem)
    for s in all_sources():
        if any(rule <= words for rule in s.files):
            return s.label
    sample = text[:SAMPLE_CHARS]
    for s in all_sources():
        for site, about, unless in s.web:
            if site.search(sample) and (not about or about.search(sample)) and not (unless and unless.search(sample)):
                return s.label
    return None


def states() -> dict[str, str]:
    return {s.label: s.state for s in all_sources() if s.state}


def federal_labels() -> frozenset[str]:
    return frozenset(s.label for s in all_sources() if s.federal)


def international_labels() -> frozenset[str]:
    return frozenset(s.label for s in all_sources() if s.country != "US")


def count_family() -> dict[str, str]:
    """Labels that are counted together with another source."""
    return {s.label: s.counts_as for s in all_sources() if s.counts_as}


def page_cards() -> list[dict[str, Any]]:
    """The cards of the Sources page, in table order. ``labels`` are the stored labels a card counts."""
    cards = []
    for s in all_sources():
        if s.page:
            labels = [s.label, *s.aliases, *(o.label for o in all_sources() if o.counts_as == s.label)]
            card = {"type": "Official website", **s.page, "url": s.link, "labels": [n.upper() for n in labels]}
            card["links"] = [{"url": s.link, **link} for link in card["links"]]
            cards.append(card)
    return cards
