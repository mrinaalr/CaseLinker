"""robots.txt decisions. No network."""

from urllib.robotparser import RobotFileParser

import pytest

from collector.http_policy import COLLECTOR_UA, BlockedHost, HostPolicy, RobotsDenied, _crawl_delay


class _Resp:
    def __init__(self, status: int, text: str = "") -> None:
        self.status_code = status
        self.text = text


def _policy(body: str) -> HostPolicy:
    def get(_url, _headers):
        return _Resp(200, body)

    return HostPolicy(session_get=get, gap_s=0)


def test_crawl_delay_for_star_agent():
    body = "User-agent: *\nCrawl-delay: 10\nDisallow:\n"
    assert _crawl_delay(body) == 10


def test_crawl_delay_above_the_first_group_still_counts():
    assert _crawl_delay("Crawl-delay: 10\n\nUser-agent: *\nDisallow: /wp-admin/\n") == 10
    assert _crawl_delay("Crawl-delay: 10\n\nUser-agent: *\nCrawl-delay: 2\n") == 2
    assert _crawl_delay("User-agent: OtherBot\nCrawl-delay: 10\n\nUser-agent: *\nDisallow:\n") == 0


def test_disallow_search_and_pdf_and_year():
    body = """
User-agent: *
Disallow: /search
Disallow: *.pdf
Disallow: /what-s-happening/news/2020/
Disallow: /wp-json/
Allow: /
"""
    policy = _policy(body)
    ok = "https://example.gov/news/child-case"
    policy.acquire(ok)
    for blocked in (
        "https://example.gov/search?q=child",
        "https://example.gov/files/report.pdf",
        "https://example.gov/what-s-happening/news/2020/may/story",
        "https://example.gov/wp-json/wp/v2/posts",
    ):
        try:
            policy.acquire(blocked)
        except RobotsDenied:
            continue
        raise AssertionError(blocked)


def test_missing_robots_allows_fetch():
    def get(_url, _headers):
        return _Resp(404, "")

    policy = HostPolicy(session_get=get, gap_s=0)
    policy.acquire("https://example.gov/news/one")


def test_user_agent_is_not_a_browser():
    assert "Mozilla" not in COLLECTOR_UA
    assert "CaseLinkerCollector" in COLLECTOR_UA
    parser = RobotFileParser()
    parser.parse(["User-agent: *", "Disallow: /search"])
    assert parser.can_fetch(COLLECTOR_UA, "https://example.gov/search") is False
    assert parser.can_fetch(COLLECTOR_UA, "https://example.gov/news/one") is True


def test_wildcard_query_disallow_refuses_matching_query():
    policy = _policy("User-agent: *\nDisallow: /*?s=\n")
    with pytest.raises(RobotsDenied):
        policy.acquire("https://example.gov/?s=child")
    policy.acquire("https://example.gov/news/1")


def test_wildcard_infix_disallow_refuses_prefix_match_with_trailing_segments():
    policy = _policy("User-agent: *\nDisallow: /*/print\n")
    with pytest.raises(RobotsDenied):
        policy.acquire("https://example.gov/news/print/12")


def test_wildcard_end_anchor_disallow_matches_exact_end_only():
    policy = _policy("User-agent: *\nDisallow: /*.pdf$\n")
    with pytest.raises(RobotsDenied):
        policy.acquire("https://example.gov/a/b.pdf")
    policy.acquire("https://example.gov/a/b.pdf?v=1")


def test_other_user_agent_wildcard_rule_does_not_block_us():
    policy = _policy("User-agent: BadBot\nDisallow: /*\n")
    policy.acquire("https://example.gov/news/1")


def test_more_specific_allow_overrides_wildcard_disallow():
    policy = _policy("User-agent: *\nDisallow: /*\nAllow: /news/\n")
    policy.acquire("https://example.gov/news/1")
    with pytest.raises(RobotsDenied):
        policy.acquire("https://example.gov/other/1")


def test_multiple_star_groups_are_merged():
    body = (
        "User-agent: *\n"
        "Disallow: /private/\n\n"
        "User-agent: BadBot\n"
        "Disallow: /news/\n\n"
        "User-agent: *\n"
        "Disallow: /*?page=\n"
    )
    policy = _policy(body)
    with pytest.raises(RobotsDenied):
        policy.acquire("https://example.gov/private/doc")
    with pytest.raises(RobotsDenied):
        policy.acquire("https://example.gov/news/releases?page=2")
    policy.acquire("https://example.gov/news/releases")


def test_allow_wins_equal_length_tie_and_specific_agent_overrides_star():
    tie_policy = _policy("User-agent: *\nDisallow: /news/\nAllow: /news/\n")
    tie_policy.acquire("https://example.gov/news/1")

    specific_policy = _policy(
        "User-agent: *\nDisallow: /\n\nUser-agent: CaseLinkerCollector\nAllow: /news/\n"
    )
    specific_policy.acquire("https://example.gov/news/1")


@pytest.mark.parametrize("status", [500, 502, 503])
def test_server_error_robots_blocks_without_caching(status):
    def get(_url, _headers):
        return _Resp(status)

    policy = HostPolicy(session_get=get, gap_s=0)

    with pytest.raises(BlockedHost) as exc:
        policy.acquire("https://example.gov/news/one")

    assert exc.value.status == status
    assert "example.gov" not in policy._rules


def test_server_error_robots_retries_next_request():
    responses = [_Resp(503), _Resp(200, "User-agent: *\nAllow: /\n")]

    def get(_url, _headers):
        return responses.pop(0)

    policy = HostPolicy(session_get=get, gap_s=0)

    with pytest.raises(BlockedHost):
        policy.acquire("https://example.gov/news/one")

    policy.acquire("https://example.gov/news/one")
