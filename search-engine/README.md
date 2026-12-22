# Infoseek: HUST search engine (IT4863 group project)

Search over the `hust` crawl (hust.edu.vn + subdomains), with ranking runs from lecture chapter 4 (vector space model) and an evaluation kit from chapter 5. It builds on the crawler (the repository root, or `../crawler` when the folders sit side by side) and `../search-es` (Task 2, the VSM search over col0).

Live at https://infoseek.lattana.me. Every push to `main` is tested and deployed there automatically, see [`deploy/README.md`](../deploy/README.md).

| Step | Script | Course |
|---|---|---|
| Link graph with anchor text, rebuilt from the crawl cache | `links_from_cache.py` | Ch09, Ch10 |
| Index: zones, inlink anchors, duplicates, in-link counts, word segmentation, lnc cosine norms | `build_index.py` | Ch02, Ch03, Ch04 |
| Ranking runs V1 to V4, CLI and web UI | `common.py`, `search.py`, `ui.html` | Ch04 |
| Pooling, judging, metrics, significance, fitted weights | `evaluate.py`, `judge.html` | Ch04 s.7, Ch05 |

## Setup

Python 3.10 or newer, and Docker for Elasticsearch.

```bash
cd search-engine
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# Elasticsearch 8.15 with a 1 GB heap (the search-es container used 512 MB; this one is separate)
docker start es-hust 2>/dev/null || docker run -d --name es-hust -p 9200:9200 \
  -e discovery.type=single-node -e xpack.security.enabled=false -e ES_JAVA_OPTS="-Xms1g -Xmx1g" \
  docker.elastic.co/elasticsearch/elasticsearch:8.15.3
```

Only one container can use port 9200, so stop `es-ir` first (`docker stop es-ir`) if it is running. Both indexes can also live in the same container: `col0` and `hust` don't clash.

## Build the index

```bash
python3 links_from_cache.py   # ~2 min: reads ../crawler/.scrapy/httpcache-hust, writes data/links.jsonl.gz
python3 build_index.py        # ~1-2 min: writes the "hust" index and data/index_report.json
```

`data/links.jsonl.gz` is already there (29,248 pages, 2.2 million links), so the first command is only needed after a new crawl. It skipped 1,338 brotli-compressed pages; `pip install brotli` and rerun it to include them.

Measured on the 23,020-page crawl: 1,724 exact and 711 near duplicates dropped, **20,584 pages indexed**, 1.08 million links between indexed pages, anchor text for 19,601 pages, index size 145 MB.

## Search

```bash
python3 search.py "điểm chuẩn 2025"            # run V1 (first in the list), top 10
python3 search.py "hoc phi" --run V1 -k 5       # any run, accents optional
python3 search.py "hoc phi" --host ts.hust.edu.vn
python3 search.py "xét tuyển tài năng" --compare   # top 5 of every run side by side
python3 search.py serve                          # http://localhost:8000
```

`serve` opens **Infoseek**, the web UI: a home page, results with highlighted snippets and dates, 10 pages of results, a filter by site, and a ranking-run switch. Tick "So sánh với" to show two runs side by side, and "Điểm số" to show each result's score and how far it moved between the two runs (good for the demo). Press `/` to jump to the search box. It suggests page titles as you type; these are ordered by BM25 (outside chapters 4–5), so start the server with `INFOSEEK_SUGGEST=0` to turn them off. It follows the system light or dark mode and works on a phone.

**Ý bạn là (did you mean).** When a query word is on no page, even without its accents, the results page offers a corrected query as a link: "tuyenr sinh" → *Ý bạn là: **tuyển** sinh*. The typed query is still the one searched and ranked; the runs don't change. It is the spelling correction of Ch03 s.3: for each unknown word, words of the index's term dictionary at most two edits away (Damerau-Levenshtein, one edit for words of four letters or fewer, Elasticsearch's term suggester) plus the word meant if it was typed in Telex with the accent keys left in ("hocj" → học); each is scored by edit distance and how many pages contain it, and the combination whose words appear on the most pages together, as a phrase when possible, wins. Accents come from the pages that contain the corrected words. It works on the existing index (no new fields), answers in about 20–50 ms, and gives no suggestion if Elasticsearch is slow or down; `INFOSEEK_SPELL=0` turns it off. Correct queries, unaccented ones included, get no suggestion: none of the 30 evaluation queries does.

## The ranking runs

For now the engine only uses methods from chapters 4 and 5 of the lectures. Every visible run is the
vector space model with SMART **lnc.ltc** weights (Ch04 s.3): a page's term weight is 1 + log10(tf),
the query's is idf = log10(N/df), both vectors are cosine-normalized and the score is their dot
product. Each zone (title, h1, description, inlink anchors, body) is its own vector space; the
page's ||d|| per zone is computed at index time from Elasticsearch's own term vectors
(`cos_norm.<zone>`), ||q|| per query from the same df, so the score is exactly the slides' cosine.
Words are folded to their unaccented form for this ("học" and "hoc" are one dimension).

| Run | What changes | Course |
|---|---|---|
| V1 | lnc.ltc cosine on title (g = 0.3) and body (0.7) | Ch04 s.3 |
| V2 | V1 with pivoted length normalization: ||d|| is replaced by slope · ||d|| + (1 − slope) · pivot, pivot = average ||d|| of the zone, slope 0.75 | Ch04 s.3 |
| V3 | Weighted zone scoring RSV = Σ g_i · cos_i over five zones (g_i sum to 1), pivoted, plus the query parser's phrase-first step: pages containing the whole query as a phrase get a fixed bonus | Ch04 s.6–7 |
| V4 | V3 + static quality: net-score(d, q) = sim(q, d) + w · g(d), with g(d) = log(1 + in-links) / log(1 + max in-links) in [0, 1], in-links = number of distinct indexed pages linking to d | Ch04 s.5 |

V3/V4's zone weights, slope, phrase bonus and w come from `weights.json` once you run
`evaluate.py fit`; before that they are title 0.3, h1 0.15, description 0.1, anchor 0.15,
body 0.3, slope 0.75, phrase 0.1 and w = 0.2.

**Runs R1–R5.** The earlier runs (scripted TF-IDF, BM25 from Ch07, PageRank, pseudo-relevance
feedback from Ch06) are in `hidden_runs()` in `common.py` and are listed after V1–V4 in the CLI, the
web UI and `evaluate.py`; set `INFOSEEK_ALL_RUNS=0` to show only V1–V4. `evaluate.py fit-bm25`
fits R3/R4. `build_index.py` computes PageRank (Ch11) for R4/R5; `--no-pagerank` skips it, and every
page then gets 1.0, so R4 ranks like R3. To try another idea, add an entry to `runs()`.

## Evaluate

`eval/queries.tsv` has 30 admissions queries (15 train, 15 test), with and without accents and a few in English. Each one has a description of what counts as relevant. Edit them before judging if your group wants different ones.

```bash
python3 evaluate.py pool       # union of every run's top 10 -> eval/pool.json (about 500 pages)
python3 search.py serve        # judge at http://localhost:8000/judge: keys 0 / 1 / 2, j / k to move
python3 evaluate.py fit        # fit V3/V4: zone weights, pivot slope, phrase bonus, g(d) weight -> weights.json
python3 evaluate.py pool       # the fitted runs may rank new pages: judge those too
python3 evaluate.py eval       # P@10, R-Prec, MAP, nDCG@10, MRR on the test queries -> eval/results.md
python3 evaluate.py zone-g     # Ch04 closed form g for title vs body, from your judgments
```

On the server you only judge. Every deploy pools the top 10 of V1–V4 after restarting the site, and the **Pool, học trọng số và kết quả** panel at the top of /judge runs the other steps in the background and shows their log and the results table:

- **Tạo lại pool** runs `evaluate.py pool`.
- **Học trọng số (fit)** runs `evaluate.py fit`, then `pool` again so you can judge the pages the fitted runs bring up.
- **Tính kết quả** runs `evaluate.py eval` on the chosen split (test, train or all).

One job runs at a time, and a deploy that restarts the site cuts off a running job (it then shows as failed: start it again). The buttons need a token that only the password-protected /judge page carries.

- Grades: 0 not relevant, 1 partly relevant, 2 answers the question. P@10, R-Precision, MAP and MRR count grade 1 or 2 as relevant. nDCG uses gain 2^grade - 1.
- Judgments are saved in `eval/qrels.tsv` (TREC format) after every click, so several people can judge different queries one after another. Don't judge in two browsers at the same time.
- `eval` also writes TREC run files to `eval/runs/`, so `trec_eval eval/qrels.tsv eval/runs/V4.tsv` works too.
- The p column is a paired randomization test on nDCG@10 against V1. With 15 test queries, expect only large differences to be significant.
- `judged@10` shows how much of each run's top 10 is judged. Keep it near 1.0 by pooling again after any change to the runs.
- For the report, two people should judge the same 5 queries separately and give the agreement (Cohen's kappa).

## Tests

```bash
python -m pytest search-engine/tests    # from the repository root; no Elasticsearch needed
```

## Files

```text
search-engine/
├── common.py            ES access, index settings, ranking runs V1-V4 and R1-R5
├── links_from_cache.py  link graph + anchors from the crawl cache (stdlib only)
├── build_index.py       duplicates, anchors, in-link counts, pyvi, bulk index
├── search.py            CLI, web server (search + judging)
├── ui.html, judge.html  Infoseek web UI and judging page
├── logo.svg
├── evaluate.py          pool, eval, fit, zone-g
├── eval/queries.tsv     30 queries (train/test)
├── tests/               offline tests (run in CI)
├── data/                links.jsonl.gz, index_report.json
└── weights.json         written by `evaluate.py fit`
```
