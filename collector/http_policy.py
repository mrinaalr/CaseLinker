"""Honest collector identity and robots.txt enforcement.

Every listing or article request goes through ``acquire`` first. A disallowed
path is not requested. A 403 or a robots.txt fetch that is itself blocked
stops the host. Crawl-delay is the minimum gap between requests to that host.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from urllib.parse import urlparse

COLLECTOR_UA = (
    "CaseLinkerCollector/1.0 "
    "(+https://github.com/mrinaalr/CaseLinker; public press-release harvest)"
)
_AGENT_PRODUCT = "caselinkercollector"

# Used when a host publishes no Crawl-delay. Callers may wait longer.
POLITE_GAP_S = 1.5


class RobotsDenied(RuntimeError):
    """robots.txt disallows this URL. Do not request it."""


class BlockedHost(RuntimeError):
    """The host returned 403 or a robots.txt block. Stop this source."""

    def __init__(self, url: str, status: int) -> None:
        self.url = url
        self.status = status
        super().__init__(f"blocked {status} {url}")


@dataclass(frozen=True)
class _Rule:
    allow: bool
    length: int
    regex: re.Pattern[str]


@dataclass
class _HostRules:
    rules: tuple[_Rule, ...]
    crawl_delay: float
    blocked: bool = False


@dataclass
class HostPolicy:
    """Cache robots.txt per origin and pace requests."""

    session_get: object
    gap_s: float = POLITE_GAP_S
    _rules: dict[str, _HostRules] = field(default_factory=dict)
    _last: dict[str, float] = field(default_factory=dict)

    def headers(self, url: str, *, accept: str | None = None) -> dict[str, str]:
        origin = _origin(url)
        hdrs = {
            "User-Agent": COLLECTOR_UA,
            "Accept": accept or "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "From": "caselinker-collector@users.noreply.github.com",
        }
        if origin:
            hdrs["Referer"] = origin + "/"
        return hdrs

    def acquire(self, url: str) -> None:
        """Wait out Crawl-delay, then allow the request or raise."""
        rules = self._rules_for(url)
        host = _host(url)
        if rules.blocked:
            raise BlockedHost(url, 403)
        parsed = urlparse(url)
        target = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")
        if not _is_allowed(rules.rules, target):
            raise RobotsDenied(f"robots.txt disallows {url}")
        delay = max(self.gap_s, rules.crawl_delay)
        elapsed = time.monotonic() - self._last.get(host, 0.0)
        if host in self._last and elapsed < delay:
            time.sleep(delay - elapsed)
        self._last[host] = time.monotonic()

    def note_status(self, url: str, status: int) -> None:
        if status == 403:
            host = _host(url)
            if host in self._rules:
                self._rules[host].blocked = True
            raise BlockedHost(url, status)

    def _rules_for(self, url: str) -> _HostRules:
        host = _host(url)
        cached = self._rules.get(host)
        if cached is not None:
            return cached
        origin = _origin(url)
        robots_url = f"{origin}/robots.txt"
        # The robots file itself is not subject to its own Disallow list.
        self._last[host] = time.monotonic()
        try:
            response = self.session_get(robots_url, self.headers(robots_url, accept="text/plain,*/*"))
        except Exception as exc:
            raise BlockedHost(robots_url, 0) from exc
        status = int(getattr(response, "status_code", 0) or 0)
        if status == 403:
            rules = _HostRules(rules=(), crawl_delay=0.0, blocked=True)
            self._rules[host] = rules
            raise BlockedHost(robots_url, 403)
        if 500 <= status <= 599:
            raise BlockedHost(robots_url, status)
        body = ""
        if status == 200:
            body = getattr(response, "text", "") or ""
        parsed_rules, crawl_delay = _parse_robots(body)
        rules = _HostRules(
            rules=parsed_rules,
            crawl_delay=crawl_delay,
        )
        self._rules[host] = rules
        return rules


def _host(url: str) -> str:
    return urlparse(url).netloc.lower()


def _origin(url: str) -> str:
    parsed = urlparse(url)
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}"


def _matches_self_agent(raw_agent: str) -> bool:
    token = raw_agent.strip().lower()
    if not token:
        return False
    product = token.split("/", 1)[0].strip()
    return product == _AGENT_PRODUCT or token == COLLECTOR_UA.lower()


def _compile_rule(allow: bool, raw_pattern: str) -> _Rule | None:
    pattern = raw_pattern.strip()
    if not pattern:
        return None
    if pattern.endswith("$"):
        regex_text = "^" + re.escape(pattern[:-1]).replace(r"\*", ".*") + "$"
    else:
        regex_text = "^" + re.escape(pattern).replace(r"\*", ".*")
    return _Rule(
        allow=allow,
        length=len(pattern.encode("utf-8")),
        regex=re.compile(regex_text),
    )


def _parse_robots(body: str) -> tuple[tuple[_Rule, ...], float]:
    """Parse RFC 9309 groups/rules and Crawl-delay for our agent or ``*``."""
    has_self_group = False
    self_rules: list[_Rule] = []
    star_rules: list[_Rule] = []
    self_delay: float | None = None
    star_delay: float | None = None

    group_is_self = False
    group_is_star = False
    seen_rule = False
    above_groups = True  # some sites put Crawl-delay before the first User-agent

    for raw in body.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().lower()
        value = value.strip()
        if key == "user-agent":
            above_groups = False
            if seen_rule:
                group_is_self = False
                group_is_star = False
                seen_rule = False
            if value == "*":
                group_is_star = True
            elif _matches_self_agent(value):
                group_is_self = True
                has_self_group = True
            continue

        if not (group_is_self or group_is_star or (above_groups and key == "crawl-delay")):
            # Track whether a group exists even if it targets another agent so a later User-agent starts fresh.
            seen_rule = True
            continue

        seen_rule = True
        if key in ("allow", "disallow"):
            rule = _compile_rule(key == "allow", value)
            if rule is None:
                continue
            if group_is_self:
                self_rules.append(rule)
            if group_is_star:
                star_rules.append(rule)
        elif key == "crawl-delay":
            try:
                parsed_delay = max(0.0, float(value))
            except ValueError:
                continue
            if group_is_self:
                self_delay = parsed_delay
            if group_is_star or above_groups:
                star_delay = parsed_delay

    selected_rules = tuple(self_rules if has_self_group else star_rules)
    if has_self_group and self_delay is not None:
        delay = self_delay
    elif star_delay is not None:
        delay = star_delay
    else:
        delay = 0.0
    return selected_rules, delay


def _is_allowed(rules: tuple[_Rule, ...], target: str) -> bool:
    """Apply RFC 9309 longest-match precedence, with Allow winning ties."""
    best_length = -1
    best_allow = True
    for rule in rules:
        if rule.regex.search(target) is None:
            continue
        if rule.length > best_length or (rule.length == best_length and rule.allow and not best_allow):
            best_length = rule.length
            best_allow = rule.allow
    return best_allow


def _crawl_delay(body: str) -> float:
    """Crawl-delay for our agent or ``*`` (non-standard, but published by these hosts)."""
    _, delay = _parse_robots(body)
    return delay
