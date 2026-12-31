import asyncio

import httpx

from caselinker_mcp import public_records


BODY = (
    "<h2>Penalties</h2>"
    "<p>A fictional company pleaded guilty to:</p>"
    "<ul><li>one count of wire fraud</li><li>one count of identity theft</li></ul>"
    "<p>The company was ordered to pay a fine.</p>"
)


def _search(monkeypatch, **kwargs):
    def handler(_request):
        return httpx.Response(
            200,
            json={
                "metadata": {"resultset": {"count": 1}},
                "results": [
                    {
                        "uuid": "fictional-release",
                        "title": "Fictional enforcement action",
                        "body": BODY,
                        "url": "/opa/pr/fictional-enforcement-action",
                        "date": 1767225600,
                        "component": "Fictional Division",
                    }
                ],
            },
        )

    real = httpx.AsyncClient
    monkeypatch.setattr(
        public_records.httpx,
        "AsyncClient",
        lambda **options: real(transport=httpx.MockTransport(handler), **options),
    )
    return asyncio.run(public_records.search_doj_press_releases("fictional", **kwargs))


def test_search_preview_keeps_headings_and_list_items(monkeypatch):
    result = _search(monkeypatch)

    preview = result["results"][0]["body_preview"]
    assert "Penalties" in preview
    assert "one count of wire fraud" in preview
    assert "one count of identity theft" in preview
    assert "The company was ordered to pay a fine." in preview


def test_search_require_regex_matches_text_only_in_a_list(monkeypatch):
    result = _search(monkeypatch, require_regex="identity theft")

    assert [release["uuid"] for release in result["results"]] == ["fictional-release"]
