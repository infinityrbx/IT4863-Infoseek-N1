"""Crawl outputs for the dashboard: find them, load them (cached), browse and analyse them.

A *dataset* is one JSON-lines file of crawled pages or sitemap URLs, named by its path
relative to the crawler folder, e.g. "output/hust_pages.jsonl.gz" or "output/runs/<id>/pages.jsonl".
Only light fields are kept in memory; a page's full text is read again from disk when asked for.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import threading
import unicodedata
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

CRAWLER = Path(__file__).resolve().parents[1]
OUTPUT = CRAWLER / "output"
RUNS = OUTPUT / "runs"
# search-engine/build_index.py writes this. On the server search-engine/ sits next to crawler/,
# in the repository it is inside it.
INDEX_REPORTS = [CRAWLER.parent / "search-engine" / "data" / "index_report.json",
                 CRAWLER / "search-engine" / "data" / "index_report.json"]

PAGE_FILE = re.compile(r"^(?:[\w-]+_pages|topic_pages|sitemap_urls|pages)\.jsonl(?:\.gz)?$")
SIZE_BINS = [(0, 200), (200, 500), (500, 1000), (1000, 2000), (2000, 5000), (5000, 10000), (10000, None)]


def fold(s: str) -> str:
    s = unicodedata.normalize("NFD", (s or "").lower()).replace("đ", "d")
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def host_of(url: str) -> str:
    h = (urlsplit(url).hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def open_text(path: Path):
    return gzip.open(path, "rt", encoding="utf-8") if path.suffix == ".gz" else open(path, encoding="utf-8")


def resolve(ds: str) -> Path:
    """Dataset name -> path, refusing anything outside output/ or not a page file."""
    p = (CRAWLER / ds).resolve()
    if OUTPUT.resolve() not in p.parents or not PAGE_FILE.match(p.name) or not p.is_file():
        raise ValueError(f"unknown dataset: {ds}")
    return p


def summary_for(path: Path) -> Path | None:
    """The spider's summary JSON next to a pages file, if any."""
    d = path.parent
    if d.parent == RUNS:  # a dashboard run keeps <spider>_summary.json in its folder
        found = sorted(d.glob("*_summary.json"))
        return found[0] if found else None
    stem = path.name.split(".")[0].removesuffix("_pages")
    if stem == "topic":
        found = sorted(d.glob("topic_summary_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        return found[0] if found else None
    p = d / f"{stem}_summary.json"
    return p if p.exists() else None


def read_json(path: Path | None):
    if not path or not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def list_datasets() -> list[dict]:
    out = []
    files = [p for p in OUTPUT.glob("*") if PAGE_FILE.match(p.name)]
    if RUNS.exists():
        files += [p for p in RUNS.glob("*/*") if PAGE_FILE.match(p.name)]
    if (OUTPUT / "imports").exists():   # crawls made elsewhere and copied here, e.g. hosts that block the server
        files += [p for p in (OUTPUT / "imports").glob("*") if PAGE_FILE.match(p.name)]
    for p in sorted(files, key=lambda p: p.stat().st_mtime, reverse=True):
        st = p.stat()
        rel = str(p.relative_to(CRAWLER))
        kind = "sitemap" if p.name.startswith("sitemap_urls") else "pages"
        run = p.parent.name if p.parent.parent == RUNS else None
        if run:
            meta = read_json(p.parent / "run.json") or {}
            kind = "sitemap" if meta.get("spider") == "sitemap_urls" else "pages"
            label = f"run {run} ({meta.get('spider', '?')})"
        else:
            label = p.name
        cached = _cache.get(rel)
        out.append({"id": rel, "label": label, "kind": kind, "run": run, "bytes": st.st_size, "mtime": st.st_mtime,
                    "records": cached["n"] if cached and cached["key"] == (st.st_mtime, st.st_size) else None,
                    "summary": str(summary_for(p).relative_to(CRAWLER)) if summary_for(p) else None})
    return out


# --------------------------------------------------------------------------- loading
_cache: dict[str, dict] = {}
_lock = threading.Lock()


def _light(rec: dict, i: int) -> dict:
    url = rec.get("url") or ""
    text = rec.get("text") or ""
    topic = rec.get("topic") if isinstance(rec.get("topic"), dict) else None
    dedup = rec.get("dedup") if isinstance(rec.get("dedup"), dict) else None
    return {
        "i": i,
        "url": url,
        "host": rec.get("host") or host_of(url),
        "depth": rec.get("depth"),
        "status": rec.get("status"),
        "title": (rec.get("title") or "")[:300],
        "lang": rec.get("lang") or (rec.get("meta") or {}).get("lang"),
        "chars": rec.get("text_chars", len(text) if text else None),
        "fetched_at": rec.get("fetched_at"),
        "lastmod": rec.get("lastmod"),
        "skip_reason": rec.get("skip_reason"),
        "hash": hashlib.sha1(" ".join(text.split()).encode()).hexdigest()[:16] if text else None,
        "score": topic.get("score") if topic else None,
        "on_topic": topic.get("on_topic") if topic else None,
        "dup": bool(dedup and (dedup.get("exact_duplicate_of") or dedup.get("near_duplicate_of")
                               or dedup.get("is_duplicate"))) if dedup else None,
        "n_links": rec.get("n_links"),
        "_search": fold(f"{rec.get('title') or ''} {url}"),
    }


def load(ds: str) -> dict:
    """{"key", "n", "rows", "bad"} for a dataset, re-read only when the file changed."""
    path = resolve(ds)
    st = path.stat()
    key = (st.st_mtime, st.st_size)
    with _lock:
        c = _cache.get(ds)
        if c and c["key"] == key:
            return c
        rows, bad = [], 0
        with open_text(path) as f:
            for i, line in enumerate(f):
                if not line.strip():
                    continue
                try:
                    rows.append(_light(json.loads(line), i))
                except ValueError:
                    bad += 1  # a crawl still writing its last line
        c = {"key": key, "n": len(rows), "rows": rows, "bad": bad}
        _cache[ds] = c
        return c


def page(ds: str, i: int) -> dict:
    """The full record on line i, with long text cut."""
    with open_text(resolve(ds)) as f:
        for n, line in enumerate(f):
            if n == i:
                rec = json.loads(line)
                text = rec.get("text") or ""
                if len(text) > 30000:
                    rec["text"] = text[:30000]
                    rec["text_truncated"] = len(text)
                if isinstance(rec.get("links"), list) and len(rec["links"]) > 300:
                    rec["links_total"] = len(rec["links"])
                    rec["links"] = rec["links"][:300]
                return rec
    raise ValueError("no such page")


# --------------------------------------------------------------------------- browse
SORTS = {
    "line": lambda r: r["i"],
    "depth": lambda r: (r["depth"] is None, r["depth"] or 0, r["i"]),
    "chars": lambda r: -(r["chars"] or 0),
    "score": lambda r: -(r["score"] or 0),
    "fetched": lambda r: r["fetched_at"] or "",
    "url": lambda r: r["url"],
}


def browse(ds: str, q="", host="", depth="", status="", lang="", flag="", sort="line", offset=0, limit=50) -> dict:
    rows = load(ds)["rows"]
    terms = fold(q).split()
    def keep(r):
        if terms and not all(t in r["_search"] for t in terms):
            return False
        if host and r["host"] != host:
            return False
        if depth != "" and str(r["depth"]) != str(depth):
            return False
        if status != "" and str(r["status"]) != str(status):
            return False
        if lang and (r["lang"] or "") != lang:
            return False
        if flag == "dup" and not r["dup"]:
            return False
        if flag == "empty" and (r["chars"] or 0) >= 200:
            return False
        if flag == "on_topic" and not r["on_topic"]:
            return False
        if flag == "off_topic" and r["on_topic"] is not False:
            return False
        if flag == "skipped" and not r["skip_reason"]:
            return False
        return True
    hits = [r for r in rows if keep(r)]
    hits.sort(key=SORTS.get(sort, SORTS["line"]))
    offset, limit = max(0, int(offset)), min(200, max(1, int(limit)))
    return {"total": len(hits), "offset": offset,
            "rows": [{k: v for k, v in r.items() if k != "_search"} for r in hits[offset:offset + limit]]}


# --------------------------------------------------------------------------- analysis
def _hist(values, bins=SIZE_BINS):
    out = []
    for lo, hi in bins:
        n = sum(1 for v in values if v is not None and v >= lo and (hi is None or v < hi))
        out.append([f"{lo // 1000}k+" if hi is None else (f"{lo}–{hi}" if hi < 1000 else f"{lo / 1000:g}k–{hi / 1000:g}k"), n])
    return out


def analysis(ds: str) -> dict:
    c = load(ds)
    rows = c["rows"]
    hosts = Counter(r["host"] for r in rows)
    depths = Counter(r["depth"] for r in rows if r["depth"] is not None)
    statuses = Counter(r["status"] for r in rows if r["status"] is not None)
    langs = Counter(r["lang"] or "?" for r in rows)
    hours = Counter((r["fetched_at"] or "")[:13] for r in rows if r["fetched_at"])
    hashes = Counter(r["hash"] for r in rows if r["hash"])
    dup_groups = [(h, n) for h, n in hashes.most_common() if n > 1]
    examples = []
    for h, n in dup_groups[:10]:
        urls = [r["url"] for r in rows if r["hash"] == h][:3]
        examples.append({"count": n, "urls": urls})
    scores = [r["score"] for r in rows if r["score"] is not None]
    chars = [r["chars"] for r in rows if r["chars"] is not None]
    times = sorted(r["fetched_at"] for r in rows if r["fetched_at"])
    out = {
        "dataset": ds,
        "records": c["n"],
        "bad_lines": c["bad"],
        "hosts": len(hosts),
        "by_host": hosts.most_common(40),
        "by_depth": sorted(depths.items()),
        "by_status": sorted(statuses.items(), key=lambda kv: -kv[1]),
        "by_lang": langs.most_common(8),
        "timeline": sorted(hours.items()),
        "first_fetch": times[0] if times else None,
        "last_fetch": times[-1] if times else None,
        "size_hist": _hist(chars) if chars else [],
        "median_chars": sorted(chars)[len(chars) // 2] if chars else None,
        "short_pages": sum(1 for v in chars if v < 200),
        "exact_duplicates": sum(n - 1 for _, n in dup_groups),
        "duplicate_groups": len(dup_groups),
        "duplicate_examples": examples,
        "marked_duplicates": sum(1 for r in rows if r["dup"]),
        "skip_reasons": Counter(r["skip_reason"] for r in rows if r["skip_reason"]).most_common(),
    }
    if scores:
        top = max(scores) or 1
        step = max(1, round(top / 10))
        sc = Counter(int(s // step) * step for s in scores)
        out["score_hist"] = sorted(sc.items())
        out["on_topic"] = sum(1 for r in rows if r["on_topic"])
    path = resolve(ds)
    summ = summary_for(path)
    out["summary_file"] = str(summ.relative_to(CRAWLER)) if summ else None
    out["summary"] = read_json(summ)
    return out


def coverage(ds: str, sitemap: str = "output/sitemap_urls.jsonl") -> dict:
    """Crawl vs sitemap overlap and the Lincoln–Petersen estimate (as scripts/compare_sitemap.py)."""
    from ircrawler.urlnorm import page_key

    crawl = set()
    with open_text(resolve(ds)) as f:
        for line in f:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            crawl.add(page_key(rec.get("canonical") or rec["url"]))
            if rec.get("canonical"):
                crawl.add(page_key(rec["url"]))
    smap = {page_key(r["url"]) for r in load(sitemap)["rows"] if not r["skip_reason"]}
    both = crawl & smap
    only_c, only_s = crawl - smap, smap - crawl
    def by_host(urls):
        return Counter(host_of(u) for u in urls).most_common(10)
    return {"crawl": len(crawl), "sitemap": len(smap), "both": len(both), "only_crawl": len(only_c),
            "only_sitemap": len(only_s), "union": len(crawl | smap),
            "estimate": round(len(crawl) * len(smap) / len(both)) if both else None,
            "only_crawl_hosts": by_host(only_c), "only_sitemap_hosts": by_host(only_s),
            "only_crawl_sample": sorted(only_c)[:25], "only_sitemap_sample": sorted(only_s)[:25]}


# --------------------------------------------------------------------------- subdomains
def subdomains(ds: str = "") -> dict:
    """Hosts found by scripts/discover_subdomains.py, each with how many pages dataset ds holds for it.
    Hosts that the crawl reached but discovery never listed are added with verdict "crawled only"."""
    SUBDOMAINS, SEEDS = OUTPUT / "subdomains.json", OUTPUT / "subdomain_seeds.txt"
    found = read_json(SUBDOMAINS) or {}
    hosts = {h["host"]: dict(h) for h in found.get("hosts", []) if isinstance(h, dict) and h.get("host")}
    seeds = set()
    if SEEDS.exists():
        seeds = {ln.split("#", 1)[0].strip() for ln in SEEDS.read_text(encoding="utf-8").splitlines()} - {""}
    pages, chars = Counter(), Counter()
    if ds:
        for r in load(ds)["rows"]:
            pages[r["host"]] += 1
            chars[r["host"]] += r["chars"] or 0
    for h in pages:
        if h not in hosts and (h == "hust.edu.vn" or h.endswith(".hust.edu.vn")):
            hosts[h] = {"host": h, "verdict": "crawled only", "sources": ["crawl"]}
    rows = []
    for h, rec in hosts.items():
        rec.update(pages=pages.get(h, 0), chars=chars.get(h, 0), seed=h in seeds)
        rows.append(rec)
    rows.sort(key=lambda r: (-r["pages"], r["verdict"] != "live", r["host"]))
    verdicts = Counter(r["verdict"] for r in rows)
    live = [r for r in rows if r["verdict"] == "live"]
    return {"generated_at": found.get("generated_at"), "dataset": ds or None, "rows": rows,
            "counts": dict(verdicts), "sources": dict(Counter(s for r in rows for s in r.get("sources", []))),
            "seeds": len(seeds), "hosts_crawled": sum(1 for r in rows if r["pages"]),
            "live_not_crawled": sum(1 for r in live if not r["pages"]),
            "file": str(SUBDOMAINS.relative_to(CRAWLER)) if SUBDOMAINS.exists() else None}


def warm(names=None):
    """Load datasets in the background so the first page view is fast."""
    def go():
        for d in names or [d["id"] for d in list_datasets()]:
            try:
                load(d)
            except Exception:  # noqa: BLE001 - warming is best effort
                pass
    threading.Thread(target=go, daemon=True).start()


def index_report(max_pairs: int = 3000) -> dict:
    """The last search-index build: pages read/indexed, duplicates dropped (with pairs), pages per
    source and per host. {"missing": true} before the first build."""
    path = next((p for p in INDEX_REPORTS if p.is_file()), None)
    if path is None:
        return {"missing": True}
    rep = json.loads(path.read_text(encoding="utf-8"))
    dups = rep.get("duplicates") or []
    # near duplicates first, least similar first: those are the ones worth checking by eye
    dups.sort(key=lambda d: (d.get("kind") != "near", d.get("jaccard") if d.get("jaccard") is not None else 1))
    by_kind = Counter(d.get("kind") for d in dups)
    return {
        "built_at": rep.get("built_at"), "modified": path.stat().st_mtime, "input": rep.get("input"),
        "pages_read": rep.get("pages_read"), "pages_indexed": rep.get("pages_indexed"),
        "index_errors": rep.get("index_errors"),
        "exact_duplicates": rep.get("exact_duplicates", by_kind.get("exact", 0)),
        "near_duplicates": rep.get("near_duplicates", by_kind.get("near", 0)),
        "pages_by_source": rep.get("pages_by_source") or [],
        "pages_by_host": rep.get("pages_by_host") or [],
        "duplicates": dups[:max_pairs], "duplicates_total": len(dups),
    }
