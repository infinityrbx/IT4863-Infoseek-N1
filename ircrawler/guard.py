"""Stop spending requests where they bring nothing new.

Two guards, both learned during the crawl rather than written by hand:

* PatternYield (used by the spider): URLs are grouped by a coarse "pattern" (host, path with
  numbers and repeated segments masked, query parameter names). A fetch is *useful* when it
  gives a new content page or at least one link never seen before. Once a pattern has had
  IR_PATTERN_MIN_FETCHES fetches and at most IR_PATTERN_MIN_YIELD of them were useful, its
  remaining URLs are skipped ("low_yield_pattern"). In the 2026-11-23 crawl this would have
  stopped e.g. sdh.hust.edu.vn/home?CategoryID=&nid=&scid= (500 copies of one page) and
  research.hust.edu.vn/<lab>/<lab>/tin-tuc/... (500 x 404) after a few dozen requests.

* CrawlGuardMiddleware (downloader middleware): a host whose last IR_HOST_MAX_FAILURES
  requests in a row all failed (timeout, connection error, 403, 5xx or 429 after the retries)
  is treated as down or blocking us, and its queued requests are dropped instead of each
  waiting DOWNLOAD_TIMEOUT x (RETRY_TIMES + 1) seconds.
"""

from __future__ import annotations

import logging
import re
from urllib.parse import parse_qsl, urlsplit

from scrapy.exceptions import IgnoreRequest

from .urlnorm import host_of

logger = logging.getLogger(__name__)

_DIGIT = re.compile(r"\d")


def pattern_key(url: str) -> str:
    """https://research.hust.edu.vn/amp-lab/amp-lab/tin-tuc/x  -> research.hust.edu.vn/*/*/tin-tuc/x
    https://sdh.hust.edu.vn/home?CategoryID=117&nid=2159        -> sdh.hust.edu.vn/home?categoryid&nid
    https://hust.edu.vn/vi/news/tin-tuc/bai-viet-123.html        -> hust.edu.vn/vi/news/tin-tuc/#"""
    parts = urlsplit(url)
    out: list[str] = []
    prev = None
    for seg in (s for s in parts.path.split("/") if s):
        if seg == prev:
            out[-1] = "*"
            out.append("*")
        else:
            out.append("#" if _DIGIT.search(seg) else seg.lower())
        prev = seg
    keys = sorted({k.lower() for k, _ in parse_qsl(parts.query, keep_blank_values=True)})
    return host_of(url) + "/" + "/".join(out) + ("?" + "&".join(keys) if keys else "")


class PatternYield:
    """Counts fetched/useful per pattern. `data` is a plain dict so it can live in spider.state
    (saved with JOBDIR on pause and restored on resume)."""

    def __init__(self, data: dict, min_fetches: int = 25, min_yield: float = 0.05):
        self.data = data            # pattern -> [fetched, useful]
        self.configure(min_fetches, min_yield)

    def configure(self, min_fetches: int, min_yield: float) -> None:
        """Set the thresholds (min_fetches 0 = never stop a pattern) and re-check restored counters."""
        self.min_fetches = min_fetches if min_fetches > 0 else 10**12
        self.min_yield = min_yield
        self.stopped: set[str] = {k for k, v in self.data.items() if self._dead(v)}

    def _dead(self, v) -> bool:
        return v[0] >= self.min_fetches and v[1] <= v[0] * self.min_yield

    def record(self, url: str, useful: bool) -> bool:
        """Count one fetch. Returns True when this fetch made the pattern stop."""
        key = pattern_key(url)
        v = self.data.setdefault(key, [0, 0])
        v[0] += 1
        v[1] += int(useful)
        if key not in self.stopped and self._dead(v):
            self.stopped.add(key)
            logger.warning("Low-yield URL pattern, skipping the rest: %s (%d fetched, %d useful)", key, v[0], v[1])
            return True
        return False

    def is_stopped(self, url: str) -> bool:
        return bool(self.stopped) and pattern_key(url) in self.stopped

    def report(self) -> dict:
        return {k: {"fetched": self.data[k][0], "useful": self.data[k][1]}
                for k in sorted(self.stopped, key=lambda k: -self.data[k][0])}


def _is_failure_status(status: int) -> bool:
    return status in (403, 429) or status >= 500


class CrawlGuardMiddleware:
    """Drop requests to hosts that keep failing, and to URL patterns the spider has stopped.

    Sits below RetryMiddleware (550) and TooManyRequestsMiddleware (560), so it only sees a
    request's final outcome, after the retries."""

    def __init__(self, crawler):
        self.crawler = crawler
        self.max_failures = crawler.settings.getint("IR_HOST_MAX_FAILURES", 8)
        self.fails: dict[str, int] = {}
        self.down: set[str] = set()

    @classmethod
    def from_crawler(cls, crawler):
        return cls(crawler)

    def process_request(self, request, spider=None):
        spider = spider or self.crawler.spider
        if request.callback is None or request.url.endswith("/robots.txt"):
            return None
        host = host_of(request.url)
        if host in self.down:
            self._drop(spider, "host_down", request.url)
        yield_guard = getattr(spider, "pattern_yield", None)
        if yield_guard is not None and request.meta.get("depth", 0) > 0 and yield_guard.is_stopped(request.url):
            self._drop(spider, "low_yield_pattern", request.url)
        return None

    def _drop(self, spider, reason: str, url: str):
        if hasattr(spider, "_skip"):
            spider._skip(reason, url)
        else:
            self.crawler.stats.inc_value(f"ir/skipped/{reason}")
        raise IgnoreRequest(reason)

    def _outcome(self, url: str, failed: bool) -> None:
        if self.max_failures <= 0:
            return
        host = host_of(url)
        if not failed:
            self.fails[host] = 0
            return
        n = self.fails[host] = self.fails.get(host, 0) + 1
        if n >= self.max_failures and host not in self.down:
            self.down.add(host)
            self.crawler.stats.inc_value("ir/hosts_down")
            logger.error("%s: %d failed requests in a row, treating the host as down for the rest of this run",
                         host, n)
            spider = self.crawler.spider
            if hasattr(spider, "hosts_down"):
                spider.hosts_down[host] = n

    def process_response(self, request, response, spider=None):
        # a response from the HTTP cache says nothing about the host now: counting it as a success
        # reset the failure count, so a host that blocks us (ts.hust.edu.vn) took 40 minutes to give up
        if not request.url.endswith("/robots.txt") and "cached" not in response.flags:
            self._outcome(request.url, _is_failure_status(response.status))
        return response

    def process_exception(self, request, exception, spider=None):
        if not isinstance(exception, IgnoreRequest) and not request.url.endswith("/robots.txt"):
            self._outcome(request.url, True)
        return None


class ExcludedHostsMiddleware:
    """Drop every request to an excluded host (login portals, -a exclude_hosts=...), including the
    ones a redirect makes. The spider never schedules those hosts itself, but RedirectMiddleware
    follows a Location header anywhere: in the 2026-12-20 server crawl a hust.edu.vn link redirected
    to ts.hust.edu.vn (which blocks the server), and its robots.txt and pages timed out for 6 minutes.
    Runs before RobotsTxtMiddleware (100), so the excluded host's robots.txt is not fetched either."""

    def __init__(self, crawler):
        self.crawler = crawler

    @classmethod
    def from_crawler(cls, crawler):
        return cls(crawler)

    def process_request(self, request, spider=None):
        spider = spider or self.crawler.spider
        excluded = getattr(spider, "excluded_hosts", None)
        if not excluded or request.callback is None:   # callback None: robots.txt and other internal requests
            return None
        host = host_of(request.url)
        if host in excluded:
            if hasattr(spider, "_skip"):
                spider._skip("excluded_host", request.url)
            else:
                self.crawler.stats.inc_value("ir/skipped/excluded_host")
            raise IgnoreRequest("excluded_host")
        return None
