"""A release from the Justice Department's API keeps the addresses of the files it carries."""

from __future__ import annotations

import asyncio
import json
import sys

from caselinker.collector import harvest_doj_press, resolve_press_urls
from caselinker_mcp import public_records

RELEASE = {
    "uuid": "a1",
    "title": "Man Charged in Federal Court",
    "url": "https://www.justice.gov/usao-xx/pr/man-charged-federal-court",
    "date": "1782475200",
    "attachment": [
        {"file": {"id": "101", "resource": "file"}, "description": ""},
        {"file": {"id": "102", "resource": "file"}, "alt": "A photo of the courthouse", "title": ""},
    ],
    "body": (
        "<p>A man was charged today. Read the "
        '<a href="/usao-xx/media/103/dl?inline">complaint</a>, the '
        '<a href="https://www.justice.gov/file/104/download">affidavit</a> and '
        '<a href="/media/101/dl">the first file again</a>. '
        'More at <a href="https://example.org/media/105/dl">another site</a>.</p>'
    ),
}
FILES = [
    "https://www.justice.gov/media/101/dl",
    "https://www.justice.gov/usao-xx/media/103/dl",
    "https://www.justice.gov/file/104/dl",
]


def test_attachments_and_linked_files_are_kept_once_without_pictures():
    assert resolve_press_urls.attached_files(RELEASE) == FILES


def test_a_release_without_files_has_an_empty_list():
    assert resolve_press_urls.attached_files({"attachment": "", "body": "<p>No files.</p>"}) == []
    assert resolve_press_urls.attached_files({}) == []


def test_the_collector_keeps_the_files(tmp_path, monkeypatch):
    release = {**RELEASE, "title": "Man Sentenced in Federal Court", "body": RELEASE["body"] + "<p>The sentence was announced today.</p>"}
    page = {"results": [release], "metadata": {"resultset": {"count": 1}}}
    monkeypatch.setattr(harvest_doj_press, "api_get", lambda params: page)
    monkeypatch.setattr(harvest_doj_press, "existing_doj_urls", lambda extra=None: set())
    monkeypatch.setattr(harvest_doj_press, "justice_gov_in_other_corpus_pdfs", lambda: {})
    monkeypatch.setattr(
        sys,
        "argv",
        ["harvest_doj_press.py", "--skip-cac", "--title-term", "sentenced", "--require", "federal", "--out-dir", str(tmp_path), "--slug", "t"],
    )
    harvest_doj_press.main()
    kept = json.loads((tmp_path / "t_resolved.json").read_text())
    assert [record["files"] for record in kept] == [FILES]


def test_the_press_search_returns_the_files_newest_first(monkeypatch):
    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {"metadata": {"resultset": {"count": "444"}}, "results": [RELEASE]}

    asked = {}

    async def get(self, url, params=None, **kwargs):
        asked.update(params)
        return Response()

    monkeypatch.setattr(public_records.httpx.AsyncClient, "get", get)
    found = asyncio.run(public_records.search_doj_press_releases("Charged"))
    assert found["results"][0]["files"] == FILES
    assert found["api_result_count"] == 444
    assert (asked["sort"], asked["direction"]) == ("date", "DESC")
