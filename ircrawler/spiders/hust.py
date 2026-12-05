"""Task 1 (Nhiệm vụ 1): crawl hust.edu.vn AND its subdomains, saving page content for indexing.

    python scripts/discover_subdomains.py           # find live *.hust.edu.vn hosts first
    python -m scrapy crawl hust -s JOBDIR=crawls/hust

Start URLs: hust.edu.vn, the built-in SUBDOMAIN_SEEDS, and every host in
output/subdomain_seeds.txt (written by scripts/discover_subdomains.py from certificate logs,
links in crawled pages, other groups' lists and DNS guesses). Pass -a seeds_file= to skip it.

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

# Subdomains linked from hust.edu.vn that publish public content. Used as extra start URLs so
# that rarely-linked ones are reached too; any other *.hust.edu.vn found via links is crawled as well.
SUBDOMAIN_SEEDS = [
    # general / admissions / students
    "en", "ts", "ts-hn", "tsa", "tuyensinhdaihoc", "sdh", "ctsv", "svbk", "csv", "alumni",
    "congdoan", "ktx", "tuyendung", "bulletin", "library", "jst", "research", "htqt", "event",
    "dtlt", "clc", "bktech", "bk-fund", "xttn",
    # schools (trường)
    "soict", "sme", "scls", "smse", "sem", "seee",
    # faculties (khoa)
    "fami", "sofl", "fed", "fpt", "gdqp", "gdtc", "sep", "set", "sie", "mse", "see", "bme",
    # institutes / centres (viện)
    "iet", "fintech", "act", "ai4life", "aist", "bkcs", "icea", "navis", "vjiist", "inapro",
    "bmec", "srn", "qmfs",
]


class HustSpider(SiteCountSpider):
    name = "hust"
    custom_settings = {
        "FEEDS": {"output/hust_pages.jsonl": {"format": "jsonlines", "mode": "overwrite"}},
        # Many subdomains are crawled in parallel (still 1 request at a time per host);
        # keep the total low because several of them share servers.
        "CONCURRENT_REQUESTS": 4,
        "HTTPCACHE_ENABLED": True,
        "HTTPCACHE_GZIP": True,
        "HTTPCACHE_DIR": "httpcache-hust",
        "HTTPCACHE_IGNORE_HTTP_CODES": [429, 500, 502, 503, 504],
    }

    def __init__(self, start=None, domains="hust.edu.vn", include_subdomains="1", save_content="1",
                 max_pages_per_host="3000", summary="output/hust_summary.json", seeds_file=str(SEEDS_FILE),
                 *args, **kwargs):
        if start is None:
            start = ",".join(default_start_urls(seeds_file))
        super().__init__(start=start, domains=domains, include_subdomains=include_subdomains,
                         save_content=save_content, max_pages_per_host=max_pages_per_host,
                         summary=summary, *args, **kwargs)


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
    hosts = ["hust.edu.vn"] + [f"{s}.hust.edu.vn" for s in SUBDOMAIN_SEEDS]
    found = read_seeds_file(seeds_file)
    hosts += found
    unique = list(dict.fromkeys(hosts))
    log.info("hust start hosts: %d built-in + %d from %s = %d unique",
             len(SUBDOMAIN_SEEDS) + 1, len(found), seeds_file or "-", len(unique))
    return [f"https://{h}/" for h in unique]
