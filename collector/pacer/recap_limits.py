"""Keep CourtListener / RECAP requests inside the account's own allowance.

CourtListener applies several limits at once: 5 requests a minute, 50 an hour and 125 a day on a
free account, more on a membership. ``/api-usage/`` reports what the account has left and has its
own quota, so the limiter asks it instead of guessing. Every process that shares a token, and every
machine, then sees the same numbers.

    limiter = limiter_for(token)
    limiter.acquire()            # waits for the next free slot, or raises RecapLimitReached
    response = session.get(...)
    if response.status_code == 429:
        limiter.refused(response.headers.get("Retry-After"))

PDFs come from storage.courtlistener.com, which is not the API: ``acquire_file`` only spaces them.
"""

from __future__ import annotations

import sys
import threading
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any, Callable, Deque, Dict, Optional, Tuple

import requests

from caselinker.collector.http_policy import COLLECTOR_UA

USAGE_URL = "https://www.courtlistener.com/api/rest/v4/api-usage/"
USAGE_DOCS = "https://wiki.free.law/c/courtlistener/help/api/rest/v4/api-usage"

# (window in seconds, requests): CourtListener's documented default, used when the account's own
# numbers cannot be read.
DEFAULT_LIMITS: Tuple[Tuple[int, int], ...] = ((60, 5), (3600, 50), (86400, 125))
# Ask again after this many requests, so another process on the same token is noticed.
RECHECK_AFTER = 5
FILE_GAP_S = 2.0
# Long enough for the hourly window. A spent day raises instead of sleeping for hours.
MAX_WAIT_S = 3660.0


class RecapLimitReached(RuntimeError):
    """The allowance is spent for longer than the caller is willing to wait."""

    def __init__(self, wait_s: float, rate: str = "") -> None:
        self.wait_s = wait_s
        self.retry_at = datetime.fromtimestamp(time.time() + wait_s, timezone.utc)
        super().__init__(
            f"CourtListener limit reached{f' ({rate})' if rate else ''}. Next request possible at "
            f"{self.retry_at:%Y-%m-%d %H:%M} UTC. Files already saved are skipped on the next run."
        )


def _fetch_usage(token: str) -> Dict[str, Any]:
    response = requests.get(
        USAGE_URL, headers={"Authorization": f"Token {token}", "User-Agent": COLLECTOR_UA}, timeout=30
    )
    response.raise_for_status()
    return response.json()


def _seconds_until(stamp: Any, now: float) -> float:
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp() - now
    except ValueError:
        return 60.0


class RecapLimiter:
    """One per token. Safe to share between threads."""

    def __init__(
        self,
        token: str = "",
        *,
        usage: Callable[[str], Dict[str, Any]] = _fetch_usage,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._token = token
        self._usage = usage
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._left = 0
        self._sent: Deque[float] = deque()
        self._refused_until = 0.0
        self._last_file = 0.0

    def acquire(self, max_wait_s: float = MAX_WAIT_S) -> None:
        """Return when one API request may be sent."""
        with self._lock:
            while True:
                wait, rate = self._wait()
                if wait <= 0:
                    break
                if wait > max_wait_s:
                    raise RecapLimitReached(wait, rate)
                if wait > 90:
                    until = datetime.fromtimestamp(self._clock() + wait, timezone.utc)
                    print(f"  CourtListener limit {rate}: waiting until {until:%H:%M} UTC", file=sys.stderr)
                self._sleep(wait)
            self._left -= 1
            self._sent.append(self._clock())

    def acquire_file(self) -> None:
        """Space PDF downloads. They do not count against the API allowance."""
        with self._lock:
            wait = self._last_file + FILE_GAP_S - self._clock()
            if wait > 0:
                self._sleep(wait)
            self._last_file = self._clock()

    def refused(self, retry_after: Any = None) -> None:
        """CourtListener answered 429. Send nothing until the time it names."""
        try:
            wait = float(retry_after)
        except (TypeError, ValueError):
            wait = 60.0
        with self._lock:
            self._left = 0
            self._refused_until = max(self._refused_until, self._clock() + wait + 1)

    def _wait(self) -> Tuple[float, str]:
        """Seconds until the next request is allowed, and the limit that decides it."""
        now = self._clock()
        if now < self._refused_until:
            return self._refused_until - now, "set by a 429"
        if self._left > 0:
            return 0.0, ""
        rows = self._account_rows()
        if rows is None:
            return self._default_wait(now)
        spent = [(_seconds_until(r.get("reset_at"), now) + 1, str(r.get("rate"))) for r in rows if r["remaining"] <= 0]
        if any(r.get("blocked") for r in rows):
            raise PermissionError(f"CourtListener has blocked API access for this account. See {USAGE_DOCS}")
        if spent:
            wait, rate = max(spent)
            return max(wait, 1.0), rate
        self._left = min([RECHECK_AFTER] + [r["remaining"] for r in rows])
        return 0.0, ""

    def _account_rows(self) -> Optional[list]:
        """The account's main-quota rows, or None when they cannot be read."""
        if not self._token:
            return None
        try:
            rows = [r for r in self._usage(self._token)["current_usage"] if r.get("scope") == "user"]
            return rows if rows and all(isinstance(r["remaining"], int) for r in rows) else None
        except (requests.RequestException, KeyError, TypeError, ValueError):
            return None

    def _default_wait(self, now: float) -> Tuple[float, str]:
        """The documented defaults, counted over the requests this process sent."""
        while self._sent and self._sent[0] <= now - DEFAULT_LIMITS[-1][0]:
            self._sent.popleft()
        waits = [
            (self._sent[-limit] + window - now, f"{limit} per {window} s")
            for window, limit in DEFAULT_LIMITS
            if len(self._sent) >= limit and self._sent[-limit] + window > now
        ]
        if waits:
            return max(waits)
        self._left = 1
        return 0.0, ""


_LIMITERS: Dict[str, RecapLimiter] = {}
_LIMITERS_LOCK = threading.Lock()


def limiter_for(token: str = "") -> RecapLimiter:
    """The one limiter this process uses for a token."""
    with _LIMITERS_LOCK:
        return _LIMITERS.setdefault(token, RecapLimiter(token))
