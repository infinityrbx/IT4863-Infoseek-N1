"""Rebuild the link graph (with anchor text) from the hust spider's page cache.

The hust spider saved page text but not each page's outgoing links. Its HTTP cache
(crawler/.scrapy/httpcache-hust, gzipped) still has every page's HTML, so this script
re-parses it, with no network access:

    python3 links_from_cache.py                      # default paths below
    python3 links_from_cache.py CACHE_DIR OUT.jsonl.gz

Output: one JSON line per cached HTML page:
    {"url": "<page_key of the page>", "links": [["<page_key of target>", "anchor text"], ...]}

Standard library only (Python 3.10+). Uses the crawler's own URL normalizer, so keys
match the "url" field of hust_pages.jsonl.
"""
from __future__ import annotations

import ast
import gzip
import zlib
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from html.parser import HTMLParser
from urllib.parse import urljoin

HERE = os.path.dirname(os.path.abspath(__file__))


def _crawler_dir():
    """The crawler checkout: ../crawler (folders side by side) or .. (search-engine inside the crawler repo)."""
    for d in (os.path.join(HERE, "..", "crawler"), os.path.join(HERE, "..")):
        if os.path.isdir(os.path.join(d, "ircrawler")):
            return os.path.abspath(d)
    raise SystemExit("Can't find the crawler (ircrawler/) next to or above search-engine/.")


CRAWLER = _crawler_dir()
sys.path.insert(0, CRAWLER)

from ircrawler.urlnorm import page_key  # noqa: E402

DEFAULT_CACHE = os.path.join(CRAWLER, ".scrapy", "httpcache-hust", "hust")
DEFAULT_OUT = os.path.join(HERE, "data", "links.jsonl.gz")
SKIP_PREFIX = ("#", "javascript:", "mailto:", "tel:", "data:")

try:  # ~4% of hust.edu.vn pages are brotli-compressed; pip install brotli to read them too
    import brotli
except ImportError:
    brotli = None


class LinkParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.base = None
        self.links = []       # [href, [text parts], alt]
        self._open = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "base" and a.get("href") and self.base is None:
            self.base = a["href"]
        elif tag == "a":
            self._open = [a.get("href") or "", [], a.get("title") or a.get("aria-label") or ""]
            self.links.append(self._open)
        elif tag == "img" and self._open is not None and not self._open[2]:
            self._open[2] = a.get("alt") or ""

    def handle_endtag(self, tag):
        if tag == "a":
            self._open = None

    def handle_data(self, data):
        if self._open is not None:
            self._open[1].append(data)


def read_gz(path):
    with open(path, "rb") as f:
        raw = f.read()
    try:
        return gzip.decompress(raw)
    except OSError:  # cache written without HTTPCACHE_GZIP
        return raw


def parse_entry(entry_dir):
    try:
        meta = ast.literal_eval(read_gz(os.path.join(entry_dir, "meta")).decode("utf-8", "replace"))
        if int(meta.get("status", 0)) // 100 != 2:
            return None
        headers = read_gz(os.path.join(entry_dir, "response_headers")).decode("latin-1").lower()
        if "text/html" not in headers:
            return None
        body = read_gz(os.path.join(entry_dir, "response_body"))
        # The cache stores the body as the server sent it (before Scrapy decompresses it).
        for line in headers.splitlines():
            if line.startswith("content-encoding:"):
                for enc in reversed([e.strip() for e in line.split(":", 1)[1].split(",")]):
                    if enc in ("gzip", "x-gzip"):
                        body = gzip.decompress(body)
                    elif enc == "deflate":
                        try:
                            body = zlib.decompress(body)
                        except zlib.error:
                            body = zlib.decompress(body, -zlib.MAX_WBITS)
                    elif enc == "br":
                        if brotli is None:
                            return {"skipped": "br"}
                        body = brotli.decompress(body)
        html = body.decode("utf-8", "replace")
    except (OSError, ValueError, SyntaxError, zlib.error, EOFError):
        return None
    page_url = meta.get("response_url") or meta.get("url")
    p = LinkParser()
    try:
        p.feed(html)
    except Exception:  # malformed HTML: keep what was parsed
        pass
    base = urljoin(page_url, p.base) if p.base else page_url
    src = page_key(page_url)
    out, seen = [], set()
    for href, parts, alt in p.links:
        href = href.strip()
        if not href or href.lower().startswith(SKIP_PREFIX):
            continue
        try:
            target = page_key(urljoin(base, href))
        except ValueError:
            continue
        if not target.startswith("http") or target == src:
            continue
        anchor = " ".join(" ".join(parts).split()) or " ".join(alt.split())
        key = (target, anchor)
        if key not in seen:
            seen.add(key)
            out.append([target, anchor[:200]])
    return {"url": src, "links": out}


def entry_dirs(cache):
    for d1 in os.scandir(cache):
        if d1.is_dir():
            for d2 in os.scandir(d1.path):
                if d2.is_dir():
                    yield d2.path


def main():
    cache = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_CACHE
    out = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_OUT
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    dirs = list(entry_dirs(cache))
    print(f"{len(dirs)} cache entries in {cache}", flush=True)
    n = edges = skipped_br = 0
    seen_pages = set()
    with gzip.open(out, "wt", encoding="utf-8") as f, ProcessPoolExecutor() as ex:
        for i, rec in enumerate(ex.map(parse_entry, dirs, chunksize=64), 1):
            if rec and "skipped" in rec:
                skipped_br += 1
            elif rec and rec["url"] not in seen_pages:
                seen_pages.add(rec["url"])
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                n += 1
                edges += len(rec["links"])
            if i % 5000 == 0:
                print(f"  {i}/{len(dirs)} entries, {n} html pages, {edges} links", flush=True)
    print(f"wrote {n} pages with {edges} links to {out}")
    if skipped_br:
        print(f"skipped {skipped_br} brotli-compressed pages: pip install brotli, then rerun to include them")


if __name__ == "__main__":
    main()
