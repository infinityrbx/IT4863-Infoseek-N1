"""Shared crawl state: export on the server, skip known pages and split hosts on laptops."""
import gzip
import json
import sys
from pathlib import Path

import pytest
from scrapy.http import HtmlResponse, Request

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import export_crawl_state  # noqa: E402
from ircrawler.crawlstate import in_shard, load_state, parse_shard, write_state  # noqa: E402
from ircrawler.spiders.hust import HustSpider  # noqa: E402


def test_state_roundtrip_and_shards(tmp_path):
    p = tmp_path / "s.txt.gz"
    write_state(p, {"https://hust.edu.vn/a"}, {"https://ts.hust.edu.vn/x"}, ["ts.hust.edu.vn"], header="hi")
    assert gzip.open(p, "rt").readline() == "# hi\n"
    assert load_state(p) == ({"https://hust.edu.vn/a"}, ["https://ts.hust.edu.vn/x"], ["ts.hust.edu.vn"])
    assert parse_shard("") is None and parse_shard("2/3") == (1, 3)
    for bad in ("0/3", "4/3", "x"):
        with pytest.raises(ValueError):
            parse_shard(bad)
    hosts = [f"h{i}.hust.edu.vn" for i in range(60)]
    owners = [[s for s in range(3) if in_shard(h, (s, 3))] for h in hosts]
    assert all(len(o) == 1 for o in owners)                    # every host has exactly one owner
    assert {o[0] for o in owners} == {0, 1, 2}


def test_export_known_frontier_and_seeds(tmp_path):
    out = tmp_path / "output"
    (out / "imports").mkdir(parents=True)
    pages = [{"url": "https://hust.edu.vn/a", "links": ["https://hust.edu.vn/b", "https://hust.edu.vn/a/",
                                                        "https://ctt.hust.edu.vn/x", "https://example.com/"]},
             {"url": "https://ts.hust.edu.vn/", "canonical": "https://ts.hust.edu.vn/vi"}]
    with gzip.open(out / "hust_pages.jsonl.gz", "wt") as f:
        f.writelines(json.dumps(p) + "\n" for p in pages)
    (out / "imports" / "mac_pages.jsonl").write_text(json.dumps({"url": "https://hust.edu.vn/c"}) + "\n")
    (out / "subdomain_seeds.txt").write_text("# x\nts.hust.edu.vn\n")
    graph = tmp_path / "links.jsonl.gz"
    with gzip.open(graph, "wt") as f:
        f.write(json.dumps({"url": "https://hust.edu.vn/c", "links": [["https://sdh.hust.edu.vn/n", "tin"],
                                                                     ["https://hust.edu.vn/c", ""]]}) + "\n")
    s = export_crawl_state.export(out, tmp_path / "state.txt.gz", graph)
    known, frontier, seeds = load_state(tmp_path / "state.txt.gz")
    assert known == {"https://hust.edu.vn/a", "https://ts.hust.edu.vn/", "https://ts.hust.edu.vn/vi", "https://hust.edu.vn/c"}
    assert sorted(frontier) == ["https://hust.edu.vn/b", "https://sdh.hust.edu.vn/n"]   # not known, not excluded, in domain
    assert seeds == ["ts.hust.edu.vn"] and s["known"] == 4


def _spider(tmp_path, **kw):
    state = tmp_path / "state.txt.gz"
    write_state(state, {"https://hust.edu.vn/known"}, {"https://hust.edu.vn/new", "https://hust.edu.vn/known"},
                ["sdh.hust.edu.vn"])
    sp = HustSpider(state=str(state), seeds_file="", summary=str(tmp_path / "s.json"), **kw)

    class Stats:
        def inc_value(self, *a, **k):
            pass
    sp.crawler = type("C", (), {"stats": Stats()})()
    sp.settings = type("S", (), {"getbool": lambda *a, **k: False, "get": lambda *a, **k: None,
                                 "getdict": lambda *a, **k: {}, "getlist": lambda *a, **k: [],
                                 "getint": lambda self, name, default=0: default,
                                 "getfloat": lambda self, name, default=0.0: default})()
    return sp


def test_spider_skips_known_pages_and_starts_from_frontier(tmp_path, monkeypatch):
    monkeypatch.setattr("ircrawler.spiders.site_count.configure_urlnorm", lambda settings: None)
    sp = _spider(tmp_path)
    urls = [r.url for r in sp.start_requests()]
    assert urls == ["https://hust.edu.vn/", "https://sdh.hust.edu.vn/", "https://hust.edu.vn/new"]
    body = ('<html><head><title>T</title></head><body><p>' + "nội dung " * 50 +
            '</p><a href="/known">k</a><a href="/fresh">f</a></body></html>').encode()
    resp = HtmlResponse("https://hust.edu.vn/known", body=body, encoding="utf-8",
                        request=Request("https://hust.edu.vn/known", meta={"depth": 1}))
    out = list(sp.parse(resp))
    items = [o for o in out if isinstance(o, dict)]
    follows = [o.url for o in out if isinstance(o, Request)]
    assert items == []                                            # known page: not saved again
    assert follows == ["https://hust.edu.vn/fresh"]               # deep known link: not requested
    home = HtmlResponse("https://hust.edu.vn/", body=body, encoding="utf-8",
                        request=Request("https://hust.edu.vn/", meta={"depth": 0}))
    shallow = [o.url for o in sp.parse(home) if isinstance(o, Request)]
    assert "https://hust.edu.vn/known" in shallow                 # depth 1: re-fetched for new links
    resp2 = HtmlResponse("https://hust.edu.vn/fresh", body=body.replace(b"<title>T", b"<title>Fresh").replace(
        "nội dung".encode(), "bài mới".encode()), encoding="utf-8",
                         request=Request("https://hust.edu.vn/fresh", meta={"depth": 2}))
    item = next(o for o in sp.parse(resp2) if isinstance(o, dict))
    assert "https://hust.edu.vn/known" in item["links"]           # outlinks saved for the next export


def test_spider_shard_keeps_only_its_hosts(tmp_path, monkeypatch):
    monkeypatch.setattr("ircrawler.spiders.site_count.configure_urlnorm", lambda settings: None)
    owner = next(i for i in range(1, 4) if in_shard("sdh.hust.edu.vn", (i - 1, 3)))
    urls = [r.url for r in _spider(tmp_path, shard=f"{owner}/3").start_requests()]
    assert "https://sdh.hust.edu.vn/" in urls
    other = owner % 3 + 1
    urls = [r.url for r in _spider(tmp_path, shard=f"{other}/3").start_requests()]
    assert "https://sdh.hust.edu.vn/" not in urls


def test_bad_frontier_url_does_not_end_start_requests(tmp_path, monkeypatch):
    monkeypatch.setattr("ircrawler.spiders.site_count.configure_urlnorm", lambda settings: None)
    state = tmp_path / "state.txt.gz"
    write_state(state, set(), {"https:// sdh.hust.edu.vn/x", "https://hust.edu.vn/new"}, [])
    sp = _spider(tmp_path)
    sp.state_path = str(state)
    monkeypatch.setattr(sp, "_follow_ok", lambda u: True)
    urls = [r.url for r in sp.start_requests()]
    assert "https://hust.edu.vn/new" in urls                    # 2026-12-15: ' sdh.hust.edu.vn' ended the frontier


def test_next_listing_page_alone_is_not_useful(tmp_path, monkeypatch):
    """A listing whose articles are all known only links to its next page: that fetch must count as
    useless, so the pattern guard stops walking the listing (2026-12-15: depth 4162, 18 pages saved)."""
    monkeypatch.setattr("ircrawler.spiders.site_count.configure_urlnorm", lambda settings: None)
    sp = _spider(tmp_path)
    list(sp.start_requests())
    body = ('<html><head><title>Tin tức</title></head><body><a href="/known">k</a>'
            '<a href="/tin-tuc?page=3">next</a></body></html>').encode()
    url = "https://hust.edu.vn/tin-tuc?page=2"
    resp = HtmlResponse(url, body=body, encoding="utf-8", request=Request(url, meta={"depth": 3}))
    out = [o for o in sp.parse(resp) if isinstance(o, Request)]
    assert [o.url for o in out] == ["https://hust.edu.vn/tin-tuc?page=3"]   # still followed ...
    assert sp.pattern_yield.data["hust.edu.vn/tin-tuc?page"] == [1, 0]     # ... but not useful


def test_export_adds_sitemap_urls_not_crawled(tmp_path):
    """Pages only in sitemap.xml (no link reaches them) go into the state first, known ones don't."""
    out = tmp_path / "output"
    run = out / "runs" / "20261220-010000-sitemap_urls"
    run.mkdir(parents=True)
    (out / "hust_pages.jsonl").write_text(json.dumps({"url": "https://hust.edu.vn/a",
                                                       "links": ["https://hust.edu.vn/linked"]}) + "\n")
    rows = [{"url": "https://hust.edu.vn/a/", "skip_reason": None},           # in the index already
            {"url": "https://hust.edu.vn/orphan", "skip_reason": None},
            {"url": "https://hust.edu.vn/linked", "skip_reason": None},       # also a frontier link
            {"url": "https://hust.edu.vn/tag/x", "skip_reason": "tag_archive"}]
    (out / "sitemap_urls.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows[:2]))
    (run / "pages.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows[2:]))
    s = export_crawl_state.export(out, tmp_path / "state.txt.gz", None)
    known, frontier, _ = load_state(tmp_path / "state.txt.gz")
    assert known == {"https://hust.edu.vn/a"}                     # the sitemap run is not a crawl
    assert frontier == ["https://hust.edu.vn/linked", "https://hust.edu.vn/orphan"]
    assert s["sitemap_listed"] == 3 and s["sitemap_not_crawled"] == 2 and s["frontier"] == 0
    lines = gzip.open(tmp_path / "state.txt.gz", "rt").read().splitlines()
    assert "sitemap\thttps://hust.edu.vn/orphan" in lines and not any(l.startswith("frontier") for l in lines)


def test_sitemap_urls_come_before_links(tmp_path):
    p = tmp_path / "s.txt.gz"
    write_state(p, set(), {"https://hust.edu.vn/a", "https://hust.edu.vn/z"}, [], sitemap={"https://hust.edu.vn/z"})
    assert load_state(p)[1] == ["https://hust.edu.vn/z", "https://hust.edu.vn/a"]


def test_spider_sitemap_option(tmp_path, monkeypatch):
    monkeypatch.setattr("ircrawler.spiders.site_count.configure_urlnorm", lambda settings: None)
    smap = tmp_path / "only_in_sitemap.txt"
    smap.write_text("# from compare_sitemap.py\nhttps://hust.edu.vn/orphan\nhttps://hust.edu.vn/known\n")
    urls = [r.url for r in _spider(tmp_path, sitemap=str(smap)).start_requests()]
    assert urls == ["https://hust.edu.vn/", "https://sdh.hust.edu.vn/", "https://hust.edu.vn/orphan",
                    "https://hust.edu.vn/new"]                    # known page from the sitemap: skipped


def test_refetched_known_pages_do_not_stop_their_pattern(tmp_path, monkeypatch):
    """Known pages fetched near a seed (for their links) must not count as useless fetches, or the
    pattern of new articles next to them is stopped (2026-12-15: 78 patterns, 15,640 links dropped)."""
    monkeypatch.setattr("ircrawler.spiders.site_count.configure_urlnorm", lambda settings: None)
    sp = _spider(tmp_path)
    list(sp.start_requests())
    body = ('<html><head><title>T</title></head><body><p>' + "nội dung " * 50 + '</p></body></html>').encode()
    resp = HtmlResponse("https://hust.edu.vn/known", body=body, encoding="utf-8",
                        request=Request("https://hust.edu.vn/known", meta={"depth": 1}))
    list(sp.parse(resp))
    assert sp.pattern_yield.data == {}


def test_start_and_category_pages_bypass_the_http_cache(tmp_path, monkeypatch):
    """2026-12-20: home and category pages came from the HTTP cache (the first crawl's copy), so the
    crawl never saw articles published since. They are marked ir_refresh; articles are not."""
    from ircrawler.cachepolicy import RefreshListingsPolicy
    monkeypatch.setattr("ircrawler.spiders.site_count.configure_urlnorm", lambda settings: None)
    sp = _spider(tmp_path)
    reqs = list(sp.start_requests())
    assert [r.meta["ir_refresh"] for r in reqs] == [True, True, False]    # 2 seeds, 1 frontier link
    body = ('<html><head><title>T</title></head><body><a href="/cat">c</a></body></html>').encode()
    home = HtmlResponse("https://hust.edu.vn/", body=body, encoding="utf-8",
                        request=Request("https://hust.edu.vn/", meta={"depth": 0}))
    cat = next(o for o in sp.parse(home) if isinstance(o, Request))
    assert cat.meta["ir_refresh"] is True
    deep = HtmlResponse("https://hust.edu.vn/cat", body=body.replace(b"/cat", b"/article"), encoding="utf-8",
                        request=Request("https://hust.edu.vn/cat", meta={"depth": 1}))
    art = next(o for o in sp.parse(deep) if isinstance(o, Request))
    assert art.meta["ir_refresh"] is False
    policy = RefreshListingsPolicy.__new__(RefreshListingsPolicy)
    assert not policy.is_cached_response_fresh(None, cat) and policy.is_cached_response_fresh(None, art)
