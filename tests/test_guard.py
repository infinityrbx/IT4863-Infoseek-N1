"""Crawl-waste guards: trap URL rules, low-yield URL patterns, hosts that keep failing."""

import sys
from pathlib import Path

import pytest
from scrapy.exceptions import IgnoreRequest
from scrapy.http import Request, Response

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ircrawler.filters import skip_reason_for_url  # noqa: E402
from ircrawler.guard import CrawlGuardMiddleware, ExcludedHostsMiddleware, PatternYield, pattern_key  # noqa: E402


def test_trap_rules_from_the_last_crawl():
    s = skip_reason_for_url
    assert s("https://iet.hust.edu.vn/vi/workcalendar/Vien-nang-luong/Xem-theo-tuan/Tuan-4-2034/") == "calendar"
    assert s("https://icpt.hust.edu.vn/en/workcalendar/export/123") == "calendar"
    assert s("https://soict.hust.edu.vn/innovation/consortium/www.tigren.com") == "broken_link"
    assert s("https://clc.hust.edu.vn/lich-thi/hue.nguyenthi1@hust.edu.vn") == "broken_link"
    assert s("https://ai4life.hust.edu.vn/a/%22https:/hust.edu.vn/en/news") == "broken_link"
    assert s("https://dtlt.hust.edu.vn/notification?skip=1284") == "pagination"
    assert s("https://ts.hust.edu.vn/training-cate/nganh-dao-tao-dai-hoc?alphabet=B&dgtd=k00&thtp=d07") == "query_trap"
    assert s("https://ts.hust.edu.vn/training-cate/nganh-dao-tao-dai-hoc") is None
    # pages that were really saved last time must stay allowed
    assert s("https://fed.hust.edu.vn/en/news/news/icef-2026-brings-together-16.html") is None
    assert s("https://research.hust.edu.vn/seee/tin-tuc/tin-%22hot%22-thang-4-postkGLl33") is None


def test_pattern_key():
    assert pattern_key("https://research.hust.edu.vn/amp-lab/amp-lab/tin-tuc/tuyen-dung") == \
        pattern_key("https://research.hust.edu.vn/ai4life/ai4life/tin-tuc/tuyen-dung")
    assert pattern_key("https://sdh.hust.edu.vn/home?CategoryID=117&nid=2159&scid=23") == \
        "sdh.hust.edu.vn/home?categoryid&nid&scid"
    assert pattern_key("https://hust.edu.vn/vi/news/a-123.html") == pattern_key("https://hust.edu.vn/vi/news/b-9.html")
    assert pattern_key("https://hust.edu.vn/vi/news/a") != pattern_key("https://sdh.hust.edu.vn/vi/news/a")


def test_pattern_yield_stops_useless_patterns_only():
    py = PatternYield({}, min_fetches=10, min_yield=0.1)
    for i in range(9):
        assert not py.record(f"https://sdh.hust.edu.vn/home?CategoryID=1&nid={i}", useful=False)
    assert py.record("https://sdh.hust.edu.vn/home?CategoryID=1&nid=99", useful=False)   # 10th: stops
    assert py.is_stopped("https://sdh.hust.edu.vn/home?CategoryID=7&nid=5")
    for i in range(30):   # articles: mostly useful, never stopped
        py.record(f"https://hust.edu.vn/vi/news/bai-{i}.html", useful=i % 3 != 0)
    assert not py.is_stopped("https://hust.edu.vn/vi/news/bai-999.html")
    # survives a pause/resume: the counters are a plain dict in spider.state
    assert PatternYield(py.data, min_fetches=10, min_yield=0.1).is_stopped("https://sdh.hust.edu.vn/home?nid=1&CategoryID=2")
    assert list(py.report()) == ["sdh.hust.edu.vn/home?categoryid&nid"]


class _Stats:
    def __init__(self):
        self.v = {}

    def inc_value(self, k, n=1):
        self.v[k] = self.v.get(k, 0) + n


def _mw(max_failures=3):
    spider = type("Sp", (), {"pattern_yield": PatternYield({}, min_fetches=2, min_yield=0.0),
                             "hosts_down": {}})()
    crawler = type("C", (), {"stats": _Stats(), "spider": spider,
                             "settings": type("S", (), {"getint": lambda self, k, d=0: max_failures})()})()
    return CrawlGuardMiddleware(crawler), spider


def _req(url, depth=1):
    return Request(url, callback=lambda r: None, meta={"depth": depth})


def test_host_down_after_failures_in_a_row():
    mw, spider = _mw(max_failures=3)
    ok = "https://a.hust.edu.vn/x"
    for i in range(2):
        mw.process_exception(_req(f"https://ts.hust.edu.vn/{i}"), TimeoutError())
    mw.process_response(_req("https://ts.hust.edu.vn/ok"), Response("https://ts.hust.edu.vn/ok", status=200))
    for i in range(2):   # the success above reset the count
        mw.process_response(_req(f"https://ts.hust.edu.vn/f{i}"), Response("https://ts.hust.edu.vn/", status=403))
    assert mw.process_request(_req("https://ts.hust.edu.vn/next")) is None
    mw.process_exception(_req("https://ts.hust.edu.vn/f3"), ConnectionError())
    assert spider.hosts_down == {"ts.hust.edu.vn": 3}
    with pytest.raises(IgnoreRequest):
        mw.process_request(_req("https://ts.hust.edu.vn/next"))
    assert mw.process_request(_req(ok)) is None                 # other hosts unaffected
    assert mw.process_request(Request("https://ts.hust.edu.vn/robots.txt")) is None   # robots.txt untouched


def test_queued_requests_of_stopped_pattern_are_dropped():
    mw, spider = _mw()
    spider.pattern_yield.record("https://dtlt.hust.edu.vn/notification?skip=1", False)
    spider.pattern_yield.record("https://dtlt.hust.edu.vn/notification?skip=2", False)
    with pytest.raises(IgnoreRequest):
        mw.process_request(_req("https://dtlt.hust.edu.vn/notification?skip=3"))
    assert mw.process_request(_req("https://dtlt.hust.edu.vn/notification?skip=3", depth=0)) is None   # seeds always go


def test_cached_responses_do_not_reset_host_failures():
    """2026-12-15: ts.hust.edu.vn blocks the server, but pages from the HTTP cache kept resetting
    the count, so the crawl spent 40 minutes on it."""
    mw, spider = _mw(max_failures=3)
    for i in range(3):
        mw.process_exception(_req(f"https://ts.hust.edu.vn/{i}"), ConnectionError())
        mw.process_response(_req("https://ts.hust.edu.vn/c"), Response("https://ts.hust.edu.vn/c", status=200,
                                                                       flags=["cached"]))
    assert spider.hosts_down == {"ts.hust.edu.vn": 3}


def test_redirect_to_excluded_host_is_dropped():
    """2026-12-20: a hust.edu.vn link redirected to ts.hust.edu.vn, which the server crawl excludes."""
    skipped = []
    spider = type("Sp", (), {"excluded_hosts": {"ts.hust.edu.vn"},
                             "_skip": lambda self, reason, url: skipped.append((reason, url))})()
    mw = ExcludedHostsMiddleware(type("C", (), {"stats": _Stats(), "spider": spider})())
    redirected = _req("https://ts.hust.edu.vn/tin-tuc/x?fbclid=1")
    with pytest.raises(IgnoreRequest):
        mw.process_request(redirected, spider)
    assert skipped == [("excluded_host", "https://ts.hust.edu.vn/tin-tuc/x?fbclid=1")]
    assert mw.process_request(_req("https://hust.edu.vn/a"), spider) is None
    assert mw.process_request(Request("https://ts.hust.edu.vn/robots.txt"), spider) is None   # internal: untouched
