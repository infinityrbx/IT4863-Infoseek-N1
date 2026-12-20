"""Task 1 (Nhiệm vụ 1): crawl hust.edu.vn AND its subdomains, saving page content for indexing.

    python scripts/discover_subdomains.py           # find live *.hust.edu.vn hosts first
    python -m scrapy crawl hust -s JOBDIR=crawls/hust

Start URLs: hust.edu.vn and every host in output/subdomain_seeds.txt, written by
scripts/discover_subdomains.py from certificate logs, links in crawled pages, earlier crawls
and DNS lookups. There is no hand-written host list: run discovery first. Without the file the
crawl starts from hust.edu.vn alone and reaches subdomains only through links.

Same counting/filtering rules as `site_count`, plus:
  * subdomains (*.hust.edu.vn) are crawled; login portals, webmail, LMS, grade lookup and
    library-catalogue search hosts are excluded (filters.EXCLUDED_HOSTS, extend with
    -a exclude_hosts=a.hust.edu.vn,b.hust.edu.vn);
  * each subdomain is capped at -a max_pages_per_host=3000 pages (the main site is not capped);
  * each page also stores main text (trafilatura), h1, meta tags, language and publish time,
    which is what the search index (Task 2) needs;
  * the HTTP cache is on, so pages can be re-extracted later without downloading them again.

Output: output/hust_pages.jsonl, output/hust_summary.json, output/hust_skipped.json
"""

from __future__ import annotations

import logging
from pathlib import Path

from .site_count import SiteCountSpider

SEEDS_FILE = Path(__file__).resolve().parents[2] / "output" / "subdomain_seeds.txt"
log = logging.getLogger(__name__)


class HustSpider(SiteCountSpider):
    name = "hust"
    custom_settings = {
        "FEEDS": {"output/hust_pages.jsonl": {"format": "jsonlines", "mode": "overwrite"}},
        # Up to 16 subdomains are crawled at the same time, still 1 request at a time per host
        # with DOWNLOAD_DELAY/AutoThrottle between them, so each host sees the same load as before.
        # With 4, only 4 of the ~80 hosts were being crawled at any moment and the run took
        # 4x as long (each host gives ~10 pages/min because of the delay plus ~3 s latency).
        # AutoThrottle slows a host down when its server answers slowly, which also covers
        # subdomains that share a server. Lower with -s CONCURRENT_REQUESTS=4 if a host complains.
        "CONCURRENT_REQUESTS": 16,
        "HTTPCACHE_ENABLED": True,
        "HTTPCACHE_GZIP": True,
        "HTTPCACHE_DIR": "httpcache-hust",
        "HTTPCACHE_IGNORE_HTTP_CODES": [429, 500, 502, 503, 504],
        # start pages and pages one link from them are downloaded again, everything else may come
        # from the cache (they were read from the cache, so crawls found no new articles)
        "HTTPCACHE_POLICY": "ircrawler.cachepolicy.RefreshListingsPolicy",
    }

    def __init__(self, start=None, domains="hust.edu.vn", include_subdomains="1", save_content="1",
                 max_pages_per_host="3000", summary="output/hust_summary.json", seeds_file=str(SEEDS_FILE),
                 state="", shard="", known_refetch_depth="1", sitemap="", *args, **kwargs):
        if start is None:
            start = ",".join(default_start_urls(seeds_file))
        super().__init__(start=start, domains=domains, include_subdomains=include_subdomains,
                         save_content=save_content, max_pages_per_host=max_pages_per_host,
                         summary=summary, state=state, shard=shard,
                         known_refetch_depth=known_refetch_depth, sitemap=sitemap, *args, **kwargs)


def read_seeds_file(path) -> list[str]:
    """Hosts from a discover_subdomains.py output file ('#' comments and blank lines ignored)."""
    if not path or not Path(path).is_file():
        return []
    hosts = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        h = line.split("#", 1)[0].strip().lower()
        h = h.split("://", 1)[-1].split("/", 1)[0]
        if h and (h == "hust.edu.vn" or h.endswith(".hust.edu.vn")):
            hosts.append(h)
    return hosts


def default_start_urls(seeds_file=SEEDS_FILE) -> list[str]:
    found = read_seeds_file(seeds_file)
    if not found:
        log.warning("no hosts in %s: run scripts/discover_subdomains.py (or Find subdomains in the dashboard) "
                    "first; starting from hust.edu.vn only", seeds_file or "-")
    unique = list(dict.fromkeys(["hust.edu.vn"] + found))
    log.info("hust start hosts: %d from %s (+ hust.edu.vn) = %d unique", len(found), seeds_file or "-", len(unique))
    return [f"https://{h}/" for h in unique]
