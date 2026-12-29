"""CourtListener requests stay inside the account's allowance. No network, no real waiting."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from caselinker.collector.pacer import cases2records, recap_limits
from caselinker.collector.pacer.recap_limits import RecapLimiter, RecapLimitReached


class Clock:
    def __init__(self) -> None:
        self.now = 1_800_000_000.0
        self.slept = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


class Account:
    """CourtListener's /api-usage/ answer for a free account."""

    LIMITS = (("5/min", 60, 5), ("50/hour", 3600, 50), ("125/day", 86400, 125))

    def __init__(self, clock: Clock) -> None:
        self.clock, self.sent, self.asked, self.blocked = clock, [], 0, False

    def usage(self, _token: str) -> dict:
        self.asked += 1
        rows = [{"scope": "anon", "rate": "0/day", "remaining": 0, "reset_at": "2099-01-01T00:00:00Z"}]
        for rate, window, limit in self.LIMITS:
            recent = [t for t in self.sent if t > self.clock.now - window]
            reset = datetime.fromtimestamp((recent[0] if recent else self.clock.now) + window, timezone.utc)
            rows.append(
                {
                    "scope": "user",
                    "rate": rate,
                    "remaining": max(0, limit - len(recent)),
                    "reset_at": reset.isoformat().replace("+00:00", "Z"),
                    "blocked": self.blocked,
                }
            )
        return {"current_usage": rows}

    def send(self) -> None:
        """A request that breaks a limit is the failure these tests exist for."""
        self.sent.append(self.clock.now)
        for rate, window, limit in self.LIMITS:
            assert sum(t > self.clock.now - window for t in self.sent) <= limit, rate


@pytest.fixture()
def clock():
    return Clock()


@pytest.fixture()
def account(clock):
    return Account(clock)


def _limiter(clock, account):
    return RecapLimiter("token", usage=account.usage, clock=clock, sleep=clock.sleep)


def test_a_long_run_never_breaks_the_minute_or_hour_limit(clock, account):
    limiter = _limiter(clock, account)
    for _ in range(110):
        limiter.acquire()
        account.send()
    assert len(account.sent) == 110
    assert clock.now - account.sent[0] >= 2 * 3600  # 50 an hour


def test_a_spent_day_stops_and_says_when_to_come_back(clock, account):
    limiter = _limiter(clock, account)
    with pytest.raises(RecapLimitReached, match=r"125/day.*Next request possible at \d{4}-\d\d-\d\d \d\d:\d\d UTC"):
        for _ in range(126):
            limiter.acquire()
            account.send()
    assert len(account.sent) == 125


def test_another_process_on_the_same_token_is_noticed(clock, account):
    mine, theirs = _limiter(clock, account), _limiter(clock, account)
    mine.acquire()
    account.send()
    account.sent += [clock.now] * 4  # another machine spends the rest of the minute
    theirs.acquire()
    assert clock.slept and clock.now - account.sent[0] >= 60


@pytest.mark.parametrize("usage", [lambda _t: {}, lambda _t: {"current_usage": [{"scope": "user"}]}])
def test_without_the_accounts_numbers_the_documented_limits_apply(clock, account, usage):
    limiter = RecapLimiter("token", usage=usage, clock=clock, sleep=clock.sleep)
    for _ in range(60):
        limiter.acquire()
        account.send()


def test_a_429_is_waited_out(clock, account):
    limiter = _limiter(clock, account)
    limiter.acquire()
    limiter.refused("30")
    limiter.acquire()
    assert sum(clock.slept) >= 30
    limiter.refused("7200")
    with pytest.raises(RecapLimitReached):
        limiter.acquire(max_wait_s=65)


def test_a_blocked_account_is_an_error_and_not_a_wait(clock, account):
    account.blocked = True
    with pytest.raises(PermissionError, match="blocked"):
        _limiter(clock, account).acquire()
    assert clock.slept == []


def test_pdf_downloads_are_spaced_and_cost_no_requests(clock, account):
    limiter = _limiter(clock, account)
    for _ in range(3):
        limiter.acquire_file()
    assert len(clock.slept) == 2 and account.asked == 0


def test_one_token_has_one_limiter(monkeypatch):
    monkeypatch.setattr(recap_limits, "_LIMITERS", {})
    assert recap_limits.limiter_for("a") is recap_limits.limiter_for("a")
    assert recap_limits.limiter_for("a") is not recap_limits.limiter_for("b")


# --- the callers ---------------------------------------------------------------------------


class Reply:
    def __init__(self, status=200, body=None, headers=None, content=b""):
        self.status_code, self._body, self.headers, self.content = status, body or {}, headers or {}, content

    def json(self):
        return self._body

    def raise_for_status(self):
        assert self.status_code < 400, self.status_code


class CountingLimiter:
    def __init__(self):
        self.requests, self.files, self.refusals = 0, 0, []

    def acquire(self, _max_wait_s=None):
        self.requests += 1

    def acquire_file(self):
        self.files += 1

    def refused(self, retry_after=None):
        self.refusals.append(retry_after)


def _client(monkeypatch, replies):
    limiter = CountingLimiter()
    client = cases2records.CourtListenerClient("secret", limiter)
    sent = []

    def request(method, url, **kwargs):
        sent.append((method, url, kwargs.get("params")))
        return replies.pop(0)

    monkeypatch.setattr(client._session, "request", request)
    return client, limiter, sent


def test_every_collector_request_asks_the_limiter_and_every_page_too(monkeypatch):
    page_2 = cases2records.API_BASE + "search/?cursor=2"
    client, limiter, sent = _client(
        monkeypatch,
        [Reply(body={"results": [1], "next": page_2}), Reply(429, headers={"Retry-After": "9"}), Reply(body={"results": [2]})],
    )
    assert list(client.paginate("search/")) == [1, 2]
    assert limiter.requests == len(sent) == 3
    assert limiter.refusals == ["9"]


def test_the_token_goes_to_courtlisteners_api_only(monkeypatch):
    client, _, sent = _client(monkeypatch, [Reply(body={"results": [], "next": "https://example.com/next"})])
    with pytest.raises(ValueError, match="another address"):
        list(client.paginate("search/"))
    assert len(sent) == 1

    seen = {}
    monkeypatch.setattr(cases2records.requests, "get", lambda url, **kw: seen.update(url=url, **kw) or Reply(content=b"%PDF"))
    assert client.download_pdf("recap/a.pdf") == b"%PDF"
    assert seen["url"].startswith(cases2records.STORAGE_BASE)
    assert "Authorization" not in seen["headers"]


def _free(number, **extra):
    row = {"id": 100 + number, "document_number": number, "is_available": True, "filepath_local": f"recap/{number}.pdf"}
    return {**row, "short_description": "Indictment", **extra}


def test_free_mode_lists_a_docket_in_one_request_and_skips_what_is_on_disk(monkeypatch, tmp_path):
    rows = [_free(1), _free(1, attachment_number=2), _free(3, is_available=False), _free(4)]
    client, limiter, sent = _client(monkeypatch, [Reply(body={"results": rows}), Reply(body={"results": rows})])
    monkeypatch.setattr(
        cases2records.requests, "get", lambda url, **_: Reply(content=b"<html>" if "4.pdf" in url else b"%PDF-1.7")
    )
    save = lambda: cases2records.save_free_filings(  # noqa: E731
        client, case_id="az_case_001", court="azd", docket_number="2:20-cr-00000", out_dir=tmp_path
    )
    first = save()
    assert limiter.requests == 1 and sent[0][2]["available_only"] == "on"
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "pacer -- az_case_001 -- Indictment (doc 1).pdf",
        "pacer -- az_case_001 -- Indictment (doc 1-2).pdf",
    ]
    assert [e["error"] for e in first["errors"]] == ["not a PDF"]
    assert limiter.files == 3
    save()
    assert limiter.files == 4  # only the one that failed is asked for again


def test_free_mode_takes_a_docket_and_no_paid_option(monkeypatch, tmp_path):
    monkeypatch.setattr(cases2records, "_load_dotenv", lambda: None)
    calls = []
    monkeypatch.setattr(
        cases2records,
        "save_free_filings",
        lambda _client, **kw: calls.append(kw) or {"free_filings": 1, "saved": [{}], "errors": []},
    )
    args = ["--free", "--token", "t", "--court", "azd", "--docket", "2:20-cr-00000", "--corpus-id", "az_case_001"]
    assert cases2records.main(args) == 0
    assert (calls[0]["case_id"], calls[0]["court"], calls[0]["docket_number"]) == ("az_case_001", "azd", "2:20-cr-00000")
    for bad in (["--charge-pacer", "--max-spend", "5"], ["--key-docs"]):
        with pytest.raises(SystemExit):
            cases2records.main(args + bad)
    with pytest.raises(SystemExit):
        cases2records.main(["--free", "--token", "t", "--court", "azd"])


def test_a_batch_stops_when_the_allowance_is_spent(monkeypatch, tmp_path, capsys):
    tried = []

    def spent(_client, *, case_id, **_kw):
        tried.append(case_id)
        raise RecapLimitReached(7200, "125/day")

    monkeypatch.setattr(cases2records, "save_free_filings", spent)
    specs = [cases2records.CaseSpec(s, "", "", "azd", "azd", docket="2:20-cr-00000") for s in ("a", "b")]
    assert cases2records._save_free(None, specs, tmp_path) == 1
    assert tried == ["a"]
    assert "Next request possible at" in capsys.readouterr().err


def test_mcp_lookups_ask_the_limiter_and_wait_out_one_429(monkeypatch):
    from caselinker_mcp import public_records

    limiter = CountingLimiter()
    monkeypatch.setattr(public_records, "limiter_for", lambda _token="": limiter)
    replies = [Reply(429, headers={"Retry-After": "4"}), Reply(body={"results": []})]

    async def get(_url, **_kw):
        return replies.pop(0)

    reply = asyncio.run(public_records._cl_get(SimpleNamespace(get=get), "https://www.courtlistener.com/x"))
    assert reply.status_code == 200
    assert limiter.requests == 2 and limiter.refusals == ["4"]


def test_every_mcp_courtlistener_call_goes_through_the_limiter():
    import inspect

    from caselinker_mcp import public_records

    source = inspect.getsource(public_records)
    direct = [line for line in source.splitlines() if "client.get(" in line and "COURTLISTENER" in line]
    assert direct == []
