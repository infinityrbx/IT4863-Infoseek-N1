# Infoseek (IT4863, group N1)

This repository has the crawler (this folder) and the search engine built on its pages ([`search-engine/`](search-engine/README.md), live at https://infoseek.lattana.me). CI/CD: [`deploy/README.md`](deploy/README.md).

# IR crawler (IT4863) — Scrapy

Three spiders for the IT4863 Information Retrieval assignments:

| Spider | What it's for | Output |
|---|---|---|
| `site_count` | **T2**: estimate how many content pages `hust.edu.vn` has | `output/site_count_pages.jsonl`, `output/site_count_summary.json` |
| `hust` | **Nhiệm vụ 1**: crawl hust.edu.vn **and its subdomains**, saving each page's text for the search index | `output/hust_pages.jsonl`, `output/hust_summary.json`, `output/hust_skipped.json` |
| `sitemap_urls` | **T2**: list the URLs the site declares in its `sitemap.xml`, to compare with the crawl | `output/sitemap_urls.jsonl` |
| `topic` | **Group project (BTL)**: focused crawler for a topic you choose | `output/topic_pages.jsonl`, `output/topic_summary_<config>.json` |

## Dashboard

`dashboard/` is a web UI for this crawler: browse and analyse every crawl output, start, pause, resume and stop crawls with a live log, edit topic files, and hand a new `hust` crawl to the search index. Live at https://infoseek.lattana.me/crawler/ (password, as for /judge; setup in [`deploy/README.md`](deploy/README.md)). Locally, after the setup below:

```bash
python dashboard/server.py            # http://127.0.0.1:8089/
```

| Tab | What it shows / does |
|---|---|
| Overview | every pages file in `output/` and every dashboard job, with record counts |
| Pages | the pages of one crawl: search (diacritics optional), filter by host, depth, status, language, short text, duplicates, topic score; click a page for its text, metadata, headings and links |
| Analysis | pages per host, link depth, fetches per hour, text length, HTTP status, skipped URLs by reason, language, external hosts, groups of identical text; coverage against `sitemap_urls.jsonl` with the Lincoln–Petersen estimate |
| Crawls | start any of the four spiders with its options and a page/time limit; pause (Ctrl+C once, the queue is kept in `job/`), resume, stop, kill; live log and counters. *Use for index* copies a finished `hust` crawl to `output/hust_pages.jsonl` (the old one is kept as `hust_pages.prev.jsonl`), and *Rebuild search index* runs `search-engine/build_index.py` |
| Topics | edit `topics/*.yaml`, checked with the same parser the topic spider uses before saving |

Each job lives in `output/runs/<id>/` (`run.json`, `crawl.log`, `pages.jsonl`, the spider's summary and skipped files, and the `job/` queue). One job runs at a time, and the politeness settings below can't be changed from the dashboard.

## Setup

Use Python 3.10 or newer.

```bash
cd crawler
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m pytest tests             # optional: 6 quick unit tests (needs `pip install pytest`)
```

Run every `scrapy crawl ...` command from the `crawler/` folder (where `scrapy.cfg` is).

Before a real crawl, put your group name or contact in `USER_AGENT` in `ircrawler/settings.py`.

## Politeness (already on)

`ircrawler/settings.py` sets these:

- obey `robots.txt`
- wait 2 s between requests to the same site (with ±50% jitter), and slow down automatically if the server gets slow (AutoThrottle)
- one request at a time per site (hust.edu.vn starts answering 429 "Too Many Requests" above ~30 pages/min)
- on a 429, `ircrawler/middlewares.py` raises the delay (to the server's `Retry-After`, or doubles it) and retries the page up to 5 times
- no cookies
- crawl breadth-first
- the `hust` spider crawls up to 16 hosts at the same time (`CONCURRENT_REQUESTS`), each still one request at a time with the delay above

### Not wasting requests

`ircrawler/guard.py` and `ircrawler/filters.py` keep the crawl from spending requests where nothing new comes back. In the 2026-11-23 crawl about a third of the ~35,000 fetches gave no page: week-by-week work calendars, `?skip=N` copies of one page, 404s from links written without `http://`, and so on.

- **Trap URLs** are skipped before any request: NukeViet work calendars (`/workcalendar/`, reason `calendar`) and paths that contain a broken link such as `/www.example.com` or `name@hust.edu.vn` (reason `broken_link`).
- **Low-yield URL patterns.** URLs are grouped by host, path shape (numbers and repeated segments masked) and query parameter names. A fetch is useful when it gives a new page or at least one new link. After 25 fetches of a pattern with at most 5% of them useful, the rest of that pattern is skipped (reason `low_yield_pattern`). The summary lists these patterns under `low_yield_patterns`. Tune with `-s IR_PATTERN_MIN_FETCHES=25 -s IR_PATTERN_MIN_YIELD=0.05`, or turn it off with `-s IR_PATTERN_MIN_FETCHES=0`.
- **Hosts that are down or block us.** After 8 failed requests in a row to one host (timeout, connection error, 403, 5xx, or 429 after the retries), its queued requests are dropped (reason `host_down`, listed under `hosts_down`). Change with `-s IR_HOST_MAX_FAILURES=8`, or 0 to turn it off.
- **Files without an extension.** When the server says a response is not HTML, the download stops after the headers.

The summary's `fetches_by_host` shows, per host, how many responses were fetched, how many pages were saved and the mean download time, so you can see where the time went.

Don't lower the delay on the university's servers. To test without hitting the network twice, add `-s HTTPCACHE_ENABLED=1`. Re-runs then come from the disk cache in `.scrapy/httpcache`.

Useful options for any spider:

```bash
-s CLOSESPIDER_PAGECOUNT=500     # stop after 500 responses (quick sample)
-s CLOSESPIDER_TIMEOUT=3600      # stop after 1 hour
-s JOBDIR=crawls/run1            # pause with Ctrl+C once, resume by re-running the same command
-O output/other_name.jsonl       # write items to a different file (overwrites)
```

**Pause and resume (`site_count`).** With `-s JOBDIR=...`, press Ctrl+C **once** and wait for `Spider closed`. Rerun the same command to continue. The pages file is appended to, and the totals in the summary include the pages counted before the pause. To start a crawl over from scratch, delete both `output/` and the `crawls/...` folder first.

---

## Nhiệm vụ 1: crawl hust.edu.vn and its subdomains

```bash
python scripts/discover_subdomains.py --lists ../hust.edu.vn-2026/*.txt   # find subdomains first
caffeinate -i python -m scrapy crawl hust -s JOBDIR=crawls/hust
```

`scripts/discover_subdomains.py` finds `*.hust.edu.vn` hosts by itself: certificate transparency
logs (crt.sh, certspotter), links in pages already crawled, `output/*_summary.json`, any URL lists
given with `--lists`, and DNS lookups of common names. It probes each host once (DNS, then
`GET /`) and writes `output/subdomains.json` (every candidate with its verdict: live, login,
redirect, error, unreachable, no_dns, excluded) and `output/subdomain_seeds.txt` (live hosts).
The spider starts from hust.edu.vn and every host in that file. Re-run it before
each big crawl; with a JOBDIR, the new hosts are added and pages already crawled are skipped.

The command is the same as `site_count` with these defaults:

- **Subdomains are crawled.** It starts from hust.edu.vn and every live host in `output/subdomain_seeds.txt`; there is no hand-written host list, so run discovery (or **Find subdomains** in the dashboard) first. Any other `*.hust.edu.vn` found through links is crawled too.
- **Portals are excluded.** Login portals, webmail, the LMS, grade lookup and library-catalogue search (`EXCLUDED_HOSTS` in `ircrawler/filters.py`) are skipped. To add more, use `-a exclude_hosts=x.hust.edu.vn,y.hust.edu.vn`.
- **Each subdomain is capped** at 3,000 pages (`-a max_pages_per_host=...`, 0 = no cap). The main site isn't capped.
- **Each page stores its content.** Besides URL and title, every line has `text` (main content via trafilatura), `h1`, `meta`, `lang` and `publish_time`. That's the input for the search index.
- **Pages are cached** (gzipped, in `.scrapy/httpcache-hust`), so they can be re-extracted later without downloading again.
- **Speed:** each host still gets 1 request every 2 s, and 4 hosts are crawled in parallel.

### Crawling together: several laptops, no page fetched twice

Everyone runs the same crawler; the server says what is already done.

1. Download the crawl state: dashboard → Overview → **Download crawl state**
   (or `python scripts/export_crawl_state.py` on the server). It lists every page already crawled
   (`known`), links on those pages nobody has followed yet (`frontier`) and the discovered hosts (`seed`).
2. Crawl only what is new, each person taking a share of the hosts:

   ```bash
   python -m scrapy crawl hust -a state=crawl_state.txt.gz -a shard=1/3 \
       -s JOBDIR=crawls/mine -O output/mine_pages.jsonl      # person 2 uses shard=2/3, person 3 shard=3/3
   ```

   A known page is never saved again. Known pages one link from a start page (home and category
   pages) are still fetched so new articles are found through them (`-a known_refetch_depth=1`);
   deeper known pages are not requested at all. Hosts are split by a hash of the host name, so the shares never overlap. Each saved page
   now also records its in-scope `links`, so the next crawl state has a better frontier.
3. Upload `output/mine_pages.jsonl` in Overview (**Upload**; or copy it to the server's
   `output/imports/<name>_pages.jsonl`), then merge as below.

### Hosts that block the server: crawl them elsewhere and merge

Some hosts refuse the server's IP (ts.hust.edu.vn drops connections from infinity-server, which is
in Laos, but answers from Vietnam). Crawl those from a laptop and merge the pages in:

```bash
# on the laptop, from the crawler folder: only the blocked hosts, no subdomain hopping
python -m scrapy crawl hust -a start=https://ts.hust.edu.vn/ -a domains=ts.hust.edu.vn \
    -a include_subdomains=0 -a seeds_file= -O output/mac_pages.jsonl -s JOBDIR=crawls/blocked
# copy it to the server's output/imports/ (any name ending in _pages.jsonl or _pages.jsonl.gz)
scp output/mac_pages.jsonl infinity-server:infoseek/crawler/output/imports/
```

Then in the dashboard's Overview, tick the server crawl and `imports/mac_pages.jsonl`, press
**Merge selected** (or run `python scripts/merge_pages.py output/merged_pages.jsonl IN1 IN2 ...`),
press **Use for index** on `merged_pages.jsonl`, and **Rebuild search index** in Crawls.
The merge keeps one record per page (same `page_key`): an HTTP 200 over anything else, then the
copy with more text, then the newest fetch.

Each merged page records where it came from in a `source` field (`run 20261205-101750-hust`,
`import ts_mac`, ...). The search index keeps it, so `/api/sources` on the search server shows how
many indexed pages came from each crawl, and `merged_summary.json` has `content_pages_by_source`.
The merge also drops pages that the current skip rules in `ircrawler/filters.py` reject (work
calendars, filter combinations, ...), so crawls made with older rules are cleaned on the way in.
Pass `--keep-all` to `merge_pages.py` to keep them.

`output/hust_summary.json` has the page count per subdomain (`content_pages_by_host`), which is what the report needs.

## T2: How many content pages does hust.edu.vn have?

### 1. Crawl the internal links

```bash
scrapy crawl site_count                                   # only hust.edu.vn (+ www.)
scrapy crawl site_count -a include_subdomains=1           # also soict.hust.edu.vn, ts.hust.edu.vn, ...
scrapy crawl site_count -a max_depth=3 -s CLOSESPIDER_PAGECOUNT=2000   # quick trial
```

Arguments (`-a name=value`):

| Argument | Default | Meaning |
|---|---|---|
| `start` | `https://hust.edu.vn/` | Start URL(s), comma-separated |
| `domains` | `hust.edu.vn` | Domains that count as internal |
| `include_subdomains` | `0` | `1` = `*.hust.edu.vn` is internal too |
| `max_depth` | `0` (no limit) | Maximum link hops from the start page |
| `follow_listing` | `1` | Fetch pagination and tag pages to find links, but don't count them |
| `count_tag_archives` | `0` | `1` = count `/tag/...` and `/author/...` pages as content |
| `dedup_content` | `1` | Don't count a page whose visible text is identical to a page already counted |

### What counts as a "content page"

A page is counted only if all of these are true:

- **Same site.** It is on `domains`, including after redirects.
- **Real HTML page.** It returns status 2xx with an HTML content type.
- **Not an error page.** Its title doesn't read like a soft 404 ("không tìm thấy", "404", ...).
- **Not a login page.** It isn't just a login form.
- **Not excluded by its URL.** Its URL doesn't look like any of these (and its URL pattern hasn't been stopped as low-yield, see "Not wasting requests"):
  - a file: `.pdf`, `.docx`, images, `.zip`, ...
  - login: `/dang-nhap`, `/login`, `wp-login.php`, ...
  - search: `/tim-kiem`, `?q=`, `?s=`, ...
  - a feed: `/feed`, `/rss`
  - pagination: `/page/2`, `?page=2`
  - a URL trap: `?sort=`, `?print=`, Liferay `p_p_id`, ...
  - a work calendar: `/workcalendar/...`
  - a broken link: a path segment like `www.example.com` or `name@hust.edu.vn`
- **Not already counted.** Its normalized URL, its `<link rel="canonical">` and its text haven't been counted yet.

### URL normalization

The code is in `ircrawler/urlnorm.py` and the tests are in `tests/test_core.py`. These variants are all treated as one page:

```text
http://hust.edu.vn/tin-tuc/abc/
https://www.hust.edu.vn/tin-tuc/abc
https://HUST.edu.vn:443/tin-tuc//abc#top
https://hust.edu.vn/tin-tuc/abc?utm_source=fb&fbclid=xyz
https://hust.edu.vn/tin-tuc/x/../abc/index.html
→ https://hust.edu.vn/tin-tuc/abc
```

The normalizer does the following:

- lowercases the host
- treats http as https
- treats `www.` as the same host
- removes default ports
- removes `#fragment`
- removes tracking and session params (`utm_*`, `fbclid`, `gclid`, `PHPSESSID`, ...)
- sorts the remaining query params
- resolves `..` and `//`
- removes `index.html`, and ignores the trailing `/` when deciding whether two URLs are the same page (requests keep the `/`, because hust.edu.vn redirects `/a` to `/a/`)

Two settings control the http/https and `www.` rules:

- **`-s IR_FORCE_HTTPS=0`** for a site that only works over http.
- **`-s IR_STRIP_WWW=0`** if `www.` is a different site.

To skip more URL patterns, add them to the lists in `ircrawler/filters.py`. For example, set `EXTRA_SKIP_PATH_RE` for a section that generates endless URLs.

The crawl also writes `output/site_count_skipped.json`, which lists every skipped URL by reason. Skim it to check that no skip rule throws away real content pages.

### 2. Compare with the sitemap

```bash
scrapy crawl sitemap_urls                 # reads robots.txt "Sitemap:" + /sitemap.xml, /sitemap_index.xml, /wp-sitemap.xml
python scripts/compare_sitemap.py
```

The script prints the following:

- the crawl count and the sitemap count
- the overlap and the union
- a **capture-recapture (Lincoln–Petersen) estimate**, N ≈ |crawl| · |sitemap| / |crawl ∩ sitemap|

It also writes `output/only_in_crawl.txt` and `output/only_in_sitemap.txt`. Pages that are only in the sitemap are "orphan" pages that no link reaches, so a link crawl can't find them. Discuss that in the report.

### What to put in the T2 report

`output/site_count_summary.json` contains:

- `content_pages`
- pages per host and per depth
- skipped URLs by reason (`pagination`, `login`, `non_html_ext`, `duplicate_content`, ...)
- HTTP status counts

Together with the sitemap comparison, this gives you the number, how you got it, and what you excluded.

---

## Group project: topic-focused crawler

### 1. Describe your topic in a YAML file

Copy `topics/example_tuyen_sinh.yaml` (admissions at HUST) to `topics/<your_topic>.yaml` and edit it. Every key is commented in the example.

- `seeds`: start URLs
- `allowed_domains` and `include_subdomains`: the crawler never leaves these
- `keywords`: a list, or `keyword: weight`. Matching ignores case and Vietnamese diacritics, so `hoc may` matches `học máy`.
- `negative_keywords`: subtract points (e.g. `tuyển dụng` when your topic is admissions)
- `field_weights`: a keyword in the title counts more than one in the body (default title 3, h1 3, description 2, keywords 2, url 1, text 1)
- `min_score`: threshold for "on-topic"
- `max_depth`, `off_topic_tunnel`: how far to go, and through how many off-topic pages in a row
- `save_off_topic`, `drop_duplicates`, `near_dup_threshold`, `min_text_chars`

### 2. Run it

```bash
scrapy crawl topic -a config=topics/example_tuyen_sinh.yaml
scrapy crawl topic -a config=topics/my_topic.yaml -O output/my_topic.jsonl -s CLOSESPIDER_PAGECOUNT=1000
```

To tune `min_score`, set `save_off_topic: true`, run a small crawl and look at the `topic.score` values of pages you consider on-topic and off-topic.

### How it decides what to crawl

The crawler is best-first, in `ircrawler/spiders/topic.py`:

- every page is scored against the keywords
- links are followed from on-topic pages, and from at most `off_topic_tunnel` off-topic pages in a row, so it can pass through a hub page but not drift away
- links whose anchor text or URL contain a keyword get a higher Scrapy priority, so they are fetched first
- pages with less than `min_text_chars` of main text (hubs, listings) are used for links but not saved

The summary file reports the **harvest rate** (on-topic pages / fetched pages). This is the standard metric for a focused crawler and is worth putting in the report.

### Output: one JSON object per line

```jsonc
{
  "url": "https://ts.hust.edu.vn/...",            // normalized
  "fetched_url": "...", "status": 200, "depth": 2, "fetched_at": "2026-...",
  "title": "...", "h1": ["..."],
  "meta": {
    "description": "...", "keywords": ["..."], "author": null, "robots": null, "lang": "vi",
    "canonical": "https://...", "og": {"og:title": "...", "og:image": "...", "og:type": "article"}
  },
  "publish_time": {"value": "2026-03-10T09:00:00+07:00", "source": "json-ld"},
  "text": "main content extracted by trafilatura ...", "text_chars": 3456,
  "links": [{"url": "https://...", "anchor": "Điểm chuẩn 2026", "internal": true, "nofollow": false}],
  "n_links": 87,
  "topic": {"name": "...", "score": 21.0, "on_topic": true,
            "matched_keywords": ["tuyển sinh", "điểm chuẩn"], "per_field": {"title": 9.0, "text": 12.0}},
  "dedup": {"content_hash": "sha1...", "simhash": "16 hex digits",
            "exact_duplicate_of": null, "near_duplicate_of": "https://...", "near_duplicate_jaccard": 0.86}
}
```

### Where each field comes from

- **Links + anchor text.** Every `<a href>` on the page, normalized. Image links use `alt` or `title` as the anchor.
- **Main content.** `trafilatura.extract` removes menus, footers and sidebars. If it returns nothing, the crawler falls back to the plain visible text.
- **Publish time.** The crawler tries these sources in order and stops at the first that gives a date. `publish_time.source` records which one it used.
  1. `<meta>` tags such as `article:published_time`, `datePublished`, `dc.date`, ...
  2. JSON-LD `datePublished`
  3. `<time datetime>`
  4. trafilatura's date guess
  5. a date in the URL (`/2024/05/12/`, `-20240512`)
  6. a `dd/mm/yyyy` date near the top of the page
- **Duplicates.** This runs in `ircrawler/dedup.py`.
  - *Exact:* SHA-1 of the normalized main text.
  - *Near:* MinHash (128 permutations) of word 5-shingles, indexed with `datasketch.MinHashLSH`. A page whose estimated Jaccard similarity is at least `near_dup_threshold` to an earlier page gets `near_duplicate_of`.
  - *SimHash:* a 64-bit SimHash is also stored, so you can compare the two methods. Hamming distance ≤ 3 usually means near-duplicate.

## Project layout

```text
crawler/
├── scrapy.cfg
├── requirements.txt
├── ircrawler/
│   ├── settings.py          politeness, cache, normalization switches
│   ├── urlnorm.py           URL normalization + domain checks
│   ├── filters.py           skip rules (file types, login, search, pagination, errors)
│   ├── extract.py           links, meta, title/h1, trafilatura text, publish time
│   ├── dedup.py             content hash, MinHash LSH, SimHash
│   ├── topic.py             YAML topic config + keyword scorer
│   ├── pipelines.py         off-topic filter, duplicate marking
│   ├── middlewares.py       backs off on 429 Too Many Requests
│   ├── guard.py             skips low-yield URL patterns and hosts that keep failing
│   └── spiders/
│       ├── hust.py          Nhiệm vụ 1: hust.edu.vn + subdomains, with page text
│       ├── site_count.py    T2 crawl
│       ├── sitemap_urls.py  T2 sitemap list
│       └── topic.py         BTL focused crawler
├── topics/example_tuyen_sinh.yaml
├── scripts/compare_sitemap.py
└── tests/test_core.py
```

## Troubleshooting

| Problem | What to do |
|---|---|
| **The crawl finds very few pages** | Check `skipped_unique_urls_by_reason` in the summary first. A rule in `filters.py` may be too broad for this site. |
| **A JavaScript-heavy page has no links or text** | Scrapy doesn't run JavaScript. Use the page's sitemap or API, or add `scrapy-playwright` for those pages only. |
| **The crawl is very slow** | That is the 2 s politeness delay at work. Run it overnight with `-s JOBDIR=crawls/t2`, so you can stop and resume it. |
