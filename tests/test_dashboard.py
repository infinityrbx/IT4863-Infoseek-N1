"""Crawler dashboard: data layer, command building (what a crawl may and may not be started with), HTTP guards.
No network: crawls are not actually run here."""
import gzip
import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "dashboard"), str(ROOT)]

import data  # noqa: E402
import runs  # noqa: E402
import server  # noqa: E402

PAGES = [
    {"url": "https://ts.hust.edu.vn/a", "host": "ts.hust.edu.vn", "depth": 0, "status": 200, "title": "Tuyển sinh 2025",
     "lang": "vi", "fetched_at": "2026-11-22T10:01:00+00:00", "text": "điểm chuẩn năm nay", "text_chars": 18},
    {"url": "https://ts.hust.edu.vn/b", "host": "ts.hust.edu.vn", "depth": 1, "status": 200, "title": "Học phí",
     "lang": "vi", "fetched_at": "2026-11-22T10:30:00+00:00", "text": "điểm chuẩn năm nay", "text_chars": 18},
    {"url": "https://soict.hust.edu.vn/", "host": "soict.hust.edu.vn", "depth": 1, "status": 404, "title": "Not found",
     "lang": "en", "fetched_at": "2026-11-22T11:00:00+00:00", "text": "x" * 3000, "text_chars": 3000},
]


@pytest.fixture
def crawler(tmp_path, monkeypatch):
    """A throwaway crawler folder with one gzipped pages file, a sitemap and a summary."""
    out = tmp_path / "output"
    out.mkdir()
    with gzip.open(out / "hust_pages.jsonl.gz", "wt", encoding="utf-8") as f:
        for p in PAGES:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")
        f.write('{"url": "https://broken')  # a line still being written
    (out / "hust_summary.json").write_text(json.dumps({"finished_reason": "shutdown"}))
    (out / "sitemap_urls.jsonl").write_text("\n".join(json.dumps(r) for r in [
        {"url": "https://ts.hust.edu.vn/a", "skip_reason": None},
        {"url": "https://ts.hust.edu.vn/c", "skip_reason": None},
        {"url": "https://ts.hust.edu.vn/tag/x", "skip_reason": "tag_archive"}]))
    for mod, attrs in ((data, {"CRAWLER": tmp_path, "OUTPUT": out, "RUNS": out / "runs"}),
                       (runs, {"CRAWLER": tmp_path, "OUTPUT": out, "RUNS": out / "runs",
                               "INDEX_INPUT": out / "hust_pages.jsonl"})):
        for k, v in attrs.items():
            monkeypatch.setattr(mod, k, v)
    data._cache.clear()
    return tmp_path


def test_datasets_analysis_and_browse(crawler):
    ids = {d["id"] for d in data.list_datasets()}
    assert ids == {"output/hust_pages.jsonl.gz", "output/sitemap_urls.jsonl"}
    a = data.analysis("output/hust_pages.jsonl.gz")
    assert a["records"] == 3 and a["bad_lines"] == 1
    assert a["by_host"][0] == ("ts.hust.edu.vn", 2)
    assert a["exact_duplicates"] == 1 and a["short_pages"] == 2
    assert a["summary"]["finished_reason"] == "shutdown"
    assert a["timeline"] == [("2026-11-22T10", 2), ("2026-11-22T11", 1)]
    # search ignores diacritics and case; filters combine
    assert [r["url"] for r in data.browse("output/hust_pages.jsonl.gz", q="TUYEN SINH")["rows"]] == ["https://ts.hust.edu.vn/a"]
    assert data.browse("output/hust_pages.jsonl.gz", host="ts.hust.edu.vn", depth="1")["total"] == 1
    assert data.browse("output/hust_pages.jsonl.gz", status="404")["rows"][0]["host"] == "soict.hust.edu.vn"
    assert data.page("output/hust_pages.jsonl.gz", 2)["title"] == "Not found"


def test_coverage_against_sitemap(crawler):
    c = data.coverage("output/hust_pages.jsonl.gz")
    # the tag archive is filtered out, and the soict page is left out: the sitemap only lists ts.hust.edu.vn
    assert (c["crawl"], c["sitemap"], c["both"]) == (2, 2, 1)
    assert c["sitemap_hosts"] == ["ts.hust.edu.vn"]
    assert (c["excluded_crawl"], c["excluded_hosts"], c["excluded_top"]) == (1, 1, [("soict.hust.edu.vn", 1)])
    assert (c["only_crawl"], c["only_sitemap"], c["coverage"]) == (1, 1, 0.5)
    assert c["estimate"] == 4


@pytest.mark.parametrize("ds", ["../secrets.jsonl", "output/../output/hust_summary.json", "/etc/passwd", "output/nope.jsonl"])
def test_datasets_outside_output_are_refused(crawler, ds):
    with pytest.raises(ValueError):
        data.resolve(ds)


def test_build_command_allows_only_known_options(crawler):
    d = crawler / "output" / "runs" / "20260101-000000-hust"
    cmd = runs.build_command("hust", {"start": "https://ts.hust.edu.vn/", "include_subdomains": "0"},
                             {"pages": "50", "minutes": "2", "cache": "1"}, d)
    assert cmd[1:5] == ["-m", "scrapy", "crawl", "hust"]
    assert "CLOSESPIDER_PAGECOUNT=50" in cmd and "CLOSESPIDER_TIMEOUT=120" in cmd and "HTTPCACHE_ENABLED=1" in cmd
    assert cmd[cmd.index("-O") + 1] == "output/runs/20260101-000000-hust/pages.jsonl"
    assert "-o" in runs.build_command("hust", {}, {}, d, resume=True)
    for spider, args, limits in [
        ("hust", {"start": "x; rm -rf /"}, {}),
        ("hust", {"DOWNLOAD_DELAY": "0"}, {}),                # settings are not spider options
        ("hust", {}, {"DOWNLOAD_DELAY": "0"}),               # and not limits either
        ("hust", {"domains": "hust.edu.vn -s X=1"}, {}),
        ("hust", {}, {"pages": "-5"}),
        ("topic", {"config": "topics/t.yaml"}, {}),          # there is no topic spider any more
        ("shell", {}, {}),
    ]:
        with pytest.raises(ValueError):
            runs.build_command(spider, args, limits, d)
    assert not any("DOWNLOAD_DELAY" in c or "ROBOTSTXT" in c for c in cmd)


def test_promote_keeps_previous_index_input(crawler):
    out = crawler / "output"
    (out / "hust_pages.jsonl").write_text("old\n")
    for rid, spider in (("20260101-000000-hust", "hust"), ("20260102-000000-sitemap", "sitemap_urls")):
        (out / "runs" / rid).mkdir(parents=True)
        (out / "runs" / rid / "pages.jsonl").write_text('{"url": "https://a"}\n')
        runs.write({"id": rid, "kind": "crawl", "spider": spider, "state": "finished"})
    runs.promote("20260101-000000-hust")
    assert (out / "hust_pages.jsonl").read_text() == '{"url": "https://a"}\n'
    assert (out / "hust_pages.prev.jsonl").read_text() == "old\n"
    with pytest.raises(RuntimeError):
        runs.promote("20260102-000000-sitemap")   # no page text for the index
    with pytest.raises(RuntimeError):
        runs.delete("20260101-000000-hust")     # it feeds the index


def test_recover_marks_dead_runs_interrupted(crawler):
    (crawler / "output" / "runs" / "20260101-000000-hust").mkdir(parents=True)
    runs.write({"id": "20260101-000000-hust", "kind": "crawl", "state": "running", "pid": 2 ** 22 + 12345})
    runs.recover()
    assert runs.read("20260101-000000-hust")["state"] == "interrupted"


@pytest.fixture
def http(crawler):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def _req(url, body=None, headers=None):
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(), headers=headers or {})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_http_page_api_and_post_guards(http):
    code, page = _req(http + "/")
    assert code == 200 and server.TOKEN.encode() in page
    assert _req(http + "/crawler/api/datasets")[0] == 200          # works under the /crawler prefix too
    code, body = _req(http + "/api/pages?ds=output/hust_pages.jsonl.gz&q=hoc+phi")
    assert json.loads(body)["total"] == 1
    assert _req(http + "/api/page?ds=../../etc/passwd&i=0")[0] == 400
    assert _req(http + "/api/joboutput?id=bad")[0] == 400                 # the log endpoint (not /api/log: ad blockers)
    # POSTs need the page's token, and a foreign Origin is refused even with it
    assert _req(http + "/api/start", {"spider": "hust"})[0] == 403
    assert _req(http + "/api/start", {"spider": "hust"}, {"X-Token": "wrong"})[0] == 403
    assert _req(http + "/api/merge", {"datasets": []}, {"X-Token": server.TOKEN, "Origin": "https://evil.example"})[0] == 403
    assert _req(http + "/api/topics")[0] == 404                           # the Topics tab is gone
    assert _req(http + "/api/start", {"spider": "hust", "args": {"start": "file:///etc"}}, {"X-Token": server.TOKEN})[0] == 400


def test_subdomains_view_joins_discovery_and_pages(crawler):
    assert data.subdomains("")["rows"] == []   # no discovery yet
    out = crawler / "output"
    (out / "subdomains.json").write_text(json.dumps({"generated_at": "2026-12-05T11:00:00+00:00", "hosts": [
        {"host": "ts.hust.edu.vn", "verdict": "live", "sources": ["seeds", "ct"], "status": 200},
        {"host": "nxbbk.hust.edu.vn", "verdict": "live", "sources": ["ct"], "status": 200},
        {"host": "crl-root-ca.hust.edu.vn", "verdict": "infra", "sources": ["ct"]}]}))
    (out / "subdomain_seeds.txt").write_text("# seeds\nts.hust.edu.vn\nnxbbk.hust.edu.vn\n")
    s = data.subdomains("output/hust_pages.jsonl.gz")
    by = {r["host"]: r for r in s["rows"]}
    assert by["ts.hust.edu.vn"]["pages"] == 2 and by["ts.hust.edu.vn"]["seed"]
    assert by["nxbbk.hust.edu.vn"]["pages"] == 0
    assert by["soict.hust.edu.vn"]["verdict"] == "crawled only"   # crawled but never discovered
    assert s["rows"][0]["host"] == "ts.hust.edu.vn"               # most pages first
    assert (s["seeds"], s["hosts_crawled"], s["live_not_crawled"]) == (2, 2, 1)
    assert s["counts"] == {"live": 2, "infra": 1, "crawled only": 1} and s["sources"]["ct"] == 3


def test_discover_job_refused_while_another_runs(crawler, monkeypatch):
    class Busy:
        def poll(self):
            return None
    monkeypatch.setitem(runs._procs, "x", Busy())
    with pytest.raises(RuntimeError):
        runs.discover()


def test_merge_and_promote_dataset(crawler, monkeypatch):
    imports = crawler / "output" / "imports"
    imports.mkdir()
    (imports / "mac_pages.jsonl").write_text(json.dumps({"url": "https://ts.hust.edu.vn/z", "status": 200}) + "\n")
    ids = {d["id"] for d in data.list_datasets()}
    assert "output/imports/mac_pages.jsonl" in ids
    with pytest.raises(ValueError):
        runs.merge(["output/hust_pages.jsonl.gz"])                   # needs two
    with pytest.raises(ValueError):
        runs.merge(["output/hust_pages.jsonl.gz", "../etc/passwd"])  # outside output/
    launched = {}
    monkeypatch.setattr(runs, "_launch", lambda meta, cmd, cwd: launched.update(cmd=cmd, meta=meta))
    meta = runs.merge(["output/hust_pages.jsonl.gz", "output/imports/mac_pages.jsonl"])
    assert meta["kind"] == "merge" and launched["cmd"][1:] == [
        "scripts/merge_pages.py", "output/merged_pages.jsonl", "output/hust_pages.jsonl.gz", "output/imports/mac_pages.jsonl"]
    # any hust-style pages file can become the index input; gz is unpacked
    info = runs.promote_dataset("output/imports/mac_pages.jsonl")
    assert runs.INDEX_INPUT.read_text().startswith('{"url": "https://ts.hust.edu.vn/z"')
    assert runs.index_input() == info
    with pytest.raises(RuntimeError):
        runs.promote_dataset("output/sitemap_urls.jsonl")
    runs.promote_dataset("output/hust_pages.jsonl.gz")
    assert runs.INDEX_INPUT.read_text().count("\n") == 3
    assert (crawler / "output" / "hust_pages.prev.jsonl").exists()


def test_delete_only_merged_and_imported(crawler):
    out = crawler / "output"
    (out / "imports").mkdir()
    (out / "imports" / "mac_pages.jsonl").write_text('{"url": "https://a"}\n')
    (out / "merged_pages.jsonl").write_text('{"url": "https://a"}\n')
    (out / "merged_summary.json").write_text("{}")
    flags = {d["id"]: d["deletable"] for d in data.list_datasets()}
    assert flags["output/imports/mac_pages.jsonl"] and flags["output/merged_pages.jsonl"]
    assert not flags["output/hust_pages.jsonl.gz"] and not flags["output/sitemap_urls.jsonl"]
    runs.delete_dataset("output/merged_pages.jsonl")
    assert not (out / "merged_pages.jsonl").exists() and not (out / "merged_summary.json").exists()
    runs.delete_dataset("output/imports/mac_pages.jsonl")
    assert not (out / "imports" / "mac_pages.jsonl").exists()
    for ds in ("output/hust_pages.jsonl.gz", "output/sitemap_urls.jsonl"):
        with pytest.raises(RuntimeError):
            runs.delete_dataset(ds)
    with pytest.raises(ValueError):
        runs.delete_dataset("../README.md")
    assert (out / "hust_pages.jsonl.gz").exists()


def test_upload_import_and_crawl_state(crawler, monkeypatch):
    import io
    ok = (json.dumps({"url": "https://ts.hust.edu.vn/a", "text": "x"}) + "\n").encode()
    r = runs.save_import("Ruven_TS", io.BytesIO(ok), len(ok))
    assert r["saved"] == "output/imports/ruven_ts_pages.jsonl"
    gz = gzip.compress(ok)
    assert runs.save_import("mac.jsonl.gz", io.BytesIO(gz), len(gz))["saved"].endswith("mac_pages.jsonl.gz")
    for name, body in (("../x", ok), ("ok", b"not json\n"), ("ok", b"")):
        with pytest.raises(ValueError):
            runs.save_import(name, io.BytesIO(body), len(body))
    with pytest.raises(ValueError):
        runs.save_import("cut", io.BytesIO(ok), len(ok) + 10)      # shorter than announced
    assert not list((crawler / "output" / "imports").glob(".upload-*"))
    monkeypatch.setattr(runs, "SEARCH_ENGINE", crawler / "nowhere")
    (crawler / "scripts").mkdir()
    import shutil
    shutil.copy(ROOT / "scripts" / "export_crawl_state.py", crawler / "scripts")
    p = runs.crawl_state()
    text = gzip.open(p, "rt").read()
    assert "known\thttps://ts.hust.edu.vn/a" in text and "known\thttps://ts.hust.edu.vn/b" in text


def test_index_report(tmp_path, monkeypatch):
    rep = tmp_path / "index_report.json"
    monkeypatch.setattr(data, "INDEX_REPORTS", [tmp_path / "missing.json", rep])
    assert data.index_report() == {"missing": True}
    rep.write_text(json.dumps({
        "built_at": "2026-12-07T12:00:00Z", "input": "hust_pages.jsonl", "pages_read": 10, "pages_indexed": 7,
        "exact_duplicates": 1, "near_duplicates": 2,
        "pages_by_host": [["hust.edu.vn", 7]], "pages_by_source": [["run 1", 5], ["import ts_mac", 2]],
        "duplicates": [{"url": "a", "duplicate_of": "b", "kind": "exact", "jaccard": 1.0},
                       {"url": "c", "duplicate_of": "d", "kind": "near", "jaccard": 0.97},
                       {"url": "e", "duplicate_of": "f", "kind": "near", "jaccard": 0.91}]}), encoding="utf-8")
    r = data.index_report()
    assert (r["pages_indexed"], r["exact_duplicates"], r["near_duplicates"], r["duplicates_total"]) == (7, 1, 2, 3)
    assert [d["url"] for d in r["duplicates"]] == ["e", "c", "a"]      # near first, least similar first
    assert r["pages_by_source"][0] == ["run 1", 5]
    assert data.index_report(max_pairs=1)["duplicates"] == [r["duplicates"][0]]


def test_add_to_index_job(crawler, monkeypatch):
    out = crawler / "output"
    (out / "imports").mkdir()
    (out / "imports" / "mac_pages.jsonl").write_text('{"url": "https://ts.hust.edu.vn/z", "status": 200}\n')
    (out / "hust_pages.jsonl").write_text('{"url": "https://ts.hust.edu.vn/a", "status": 200}\n')
    launched = {}
    monkeypatch.setattr(runs, "_launch", lambda meta, cmd, cwd: launched.update(cmd=cmd, meta=meta))
    meta = runs.add_to_index(["output/imports/mac_pages.jsonl"])
    assert meta["kind"] == "add_index"
    assert launched["cmd"][1:3] == ["scripts/update_index.py", "output/imports/mac_pages.jsonl"]
    for bad in (["output/hust_pages.jsonl"], ["output/sitemap_urls.jsonl"], []):
        with pytest.raises(ValueError):
            runs.add_to_index(bad)


def test_fresh_crawl_can_skip_known_pages(crawler, monkeypatch):
    d = crawler / "output" / "runs" / "20260101-000000-hust"
    cmd = runs.build_command("hust", {}, {"skip_known": "1"}, d)
    assert "state=output/runs/20260101-000000-hust/crawl_state.txt.gz" in cmd
    assert not any(c.startswith("state=") for c in runs.build_command("hust", {}, {"skip_known": ""}, d))
    with pytest.raises(ValueError):
        runs.build_command("sitemap_urls", {}, {"skip_known": "1"}, d)
    launched = {}
    monkeypatch.setattr(runs, "_launch", lambda meta, cmd, cwd: launched.update(cmd=cmd))
    runs.start("hust", {}, {"skip_known": "1"})
    sh = launched["cmd"]
    assert sh[:2] == ["/bin/sh", "-c"] and sh[2].startswith(sys.executable + " scripts/export_crawl_state.py --out output/runs/")
    assert " && exec " in sh[2] and "crawl_state.txt.gz" in sh[2].split(" && exec ")[1]


def test_server_crawls_skip_hosts_that_block_the_server(crawler, monkeypatch):
    d = crawler / "output" / "runs" / "20260101-000000-hust"
    cmd = runs.build_command("hust", {}, {}, d)
    assert "exclude_hosts=ts.hust.edu.vn" in cmd
    assert not any(c.startswith("exclude_hosts=") for c in runs.build_command("sitemap_urls", {}, {}, d))
    monkeypatch.setattr(runs, "SERVER_BLOCKED_HOSTS", "")
    assert not any(c.startswith("exclude_hosts=") for c in runs.build_command("hust", {}, {}, d))
