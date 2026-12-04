# Infoseek: HUST search engine (IT4863 group project)

Search over the `hust` crawl (hust.edu.vn + subdomains), with five ranking runs from the course and an evaluation kit. It builds on the crawler (the repository root, or `../crawler` when the folders sit side by side) and `../search-es` (Task 2, the VSM search over col0).

Live at https://infoseek.lattana.me. Every push to `main` is tested and deployed there automatically, see [`deploy/README.md`](../deploy/README.md).

| Step | Script | Course |
|---|---|---|
| Link graph with anchor text, rebuilt from the crawl cache | `links_from_cache.py` | Ch09, Ch10 |
| Index: zones, inlink anchors, duplicates, PageRank, word segmentation | `build_index.py` | Ch02, Ch03, Ch11 |
| Ranking runs R1 to R5, CLI and web UI | `common.py`, `search.py`, `ui.html` | Ch04, Ch06, Ch07 |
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
python3 search.py "điểm chuẩn 2025"            # run R4, top 10
python3 search.py "hoc phi" --run R1 -k 5       # any run, accents optional
python3 search.py "hoc phi" --host ts.hust.edu.vn
python3 search.py "xét tuyển tài năng" --compare   # top 5 of every run side by side
python3 search.py serve                          # http://localhost:8000
```

`serve` opens **Infoseek**, the web UI: a home page with title suggestions as you type, results with highlighted snippets and dates, 10 pages of results, a filter by site, and a ranking-run switch. Tick "So sánh với" to show two runs side by side, and "Điểm số" to show each result's score and how far it moved between the two runs (good for the demo). Press `/` to jump to the search box. It follows the system light or dark mode and works on a phone.

## The ranking runs

All runs OR the query words and add a phrase bonus, so "tuyển sinh" ranks above pages that only contain "sinh".

| Run | What changes | Course |
|---|---|---|
| R1 | VSM: scripted TF-IDF (sqrt tf, smoothed idf, 1/sqrt(len)), title x2. Same as search-es | Ch04 |
| R2 | BM25 (ES default k1 = 1.2, b = 0.75), title x2 | Ch07 |
| R3 | BM25 summed over five zones (title, h1, description, inlink anchors, content) with weights, plus pyvi-segmented fields | Ch04 s.7, Ch02 |
| R4 | R3 + w · log10(1 + PageRank), the static quality score g(d) | Ch04 s.5, Ch11 |
| R5 | R4 + pseudo-relevance feedback: pages similar to the first-pass top 5 get a bonus | Ch06 |

The zone weights and w come from `weights.json` once you run `evaluate.py fit`. Before that, R3 to R5 use title 3, h1 2, description 1.5, anchor 1.5, content 1 and w = 1. To try another idea, add an entry to `runs()` in `common.py`; the CLI, UI and evaluation pick it up.

## Evaluate

`eval/queries.tsv` has 30 admissions queries (15 train, 15 test), with and without accents and a few in English. Each one has a description of what counts as relevant. Edit them before judging if your group wants different ones.

```bash
python3 evaluate.py pool       # union of every run's top 10 -> eval/pool.json (about 500 pages)
python3 search.py serve        # judge at http://localhost:8000/judge: keys 0 / 1 / 2, j / k to move
python3 evaluate.py fit        # fit zone weights + PageRank weight on the train queries -> weights.json
python3 evaluate.py pool       # the fitted runs may rank new pages: judge those too
python3 evaluate.py eval       # P@10, MAP, nDCG@10, MRR on the test queries -> eval/results.md
python3 evaluate.py zone-g     # Ch04 closed form g for title vs body, from your judgments
```

- Grades: 0 not relevant, 1 partly relevant, 2 answers the question. P@10, MAP and MRR count grade 1 or 2 as relevant. nDCG uses gain 2^grade - 1.
- Judgments are saved in `eval/qrels.tsv` (TREC format) after every click, so several people can judge different queries one after another. Don't judge in two browsers at the same time.
- `eval` also writes TREC run files to `eval/runs/`, so `trec_eval eval/qrels.tsv eval/runs/R4.tsv` works too.
- The p column is a paired randomization test on nDCG@10 against R2. With 15 test queries, expect only large differences to be significant.
- `judged@10` shows how much of each run's top 10 is judged. Keep it near 1.0 by pooling again after any change to the runs.
- For the report, two people should judge the same 5 queries separately and give the agreement (Cohen's kappa).

## Tests

```bash
python -m pytest search-engine/tests    # from the repository root; no Elasticsearch needed
```

## Files

```text
search-engine/
├── common.py            ES access, index settings, ranking runs R1-R5
├── links_from_cache.py  link graph + anchors from the crawl cache (stdlib only)
├── build_index.py       duplicates, anchors, PageRank, pyvi, bulk index
├── search.py            CLI, web server (search + judging)
├── ui.html, judge.html  Infoseek web UI and judging page
├── logo.svg
├── evaluate.py          pool, eval, fit, zone-g
├── eval/queries.tsv     30 queries (train/test)
├── tests/               offline tests (run in CI)
├── data/                links.jsonl.gz, index_report.json
└── weights.json         written by `evaluate.py fit`
```
