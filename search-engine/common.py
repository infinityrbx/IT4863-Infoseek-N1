"""Shared pieces: Elasticsearch access, index settings, and the ranking runs R1-R5.

Every ranking idea in the course is one entry in RUNS, so search.py, the web UI and
evaluate.py all rank the same way.
"""
from __future__ import annotations

import functools
import json
import os
import re
import unicodedata
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ES = os.environ.get("ES_URL", "http://localhost:9200")
INDEX = os.environ.get("ES_INDEX", "hust")
WEIGHTS_FILE = os.path.join(HERE, "weights.json")

# --------------------------------------------------------------------------- ES
def es(method, path, body=None):
    data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
    ctype = "application/x-ndjson" if isinstance(body, bytes) else "application/json"
    req = urllib.request.Request(ES + path, data=data, method=method, headers={"Content-Type": ctype})
    try:
        with urllib.request.urlopen(req) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if method == "DELETE" and e.code == 404:
            return {}
        raise SystemExit(f"ES {e.code}: {e.read().decode()[:800]}")
    except urllib.error.URLError as e:
        raise SystemExit(f"Can't reach Elasticsearch at {ES} ({e.reason}). Start it first, see README.md.")


# Lucene "classic" TF-IDF was removed in ES 7, so VSM is a scripted similarity (same as search-es):
# tf = sqrt(freq), idf = ln((N+1)/(df+1)) + 1, length norm = 1/sqrt(|d|).
TFIDF = ("double tf = Math.sqrt(doc.freq); double idf = Math.log((field.docCount+1.0)/(term.docFreq+1.0)) + 1.0;"
         " double norm = 1/Math.sqrt(doc.length); return query.boost * tf * idf * norm;")

# Each zone is indexed twice: BM25 (the ES default) on the field itself, VSM on <field>.vsm.
ZONE = {"type": "text", "analyzer": "vi",
        "fields": {"vsm": {"type": "text", "analyzer": "vi", "similarity": "tfidf"}}}
SEG = {"type": "text", "analyzer": "vi"}  # pyvi output: "tuyển_sinh" stays one token
ZONES = ["title", "h1", "description", "anchor", "content"]

SETTINGS = {
    "settings": {
        "number_of_shards": 1,          # one shard, so df and idf are exact
        "number_of_replicas": 0,
        "analysis": {
            "filter": {"vi_fold": {"type": "asciifolding", "preserve_original": True}},
            "analyzer": {"vi": {"tokenizer": "standard", "filter": ["lowercase", "vi_fold"]}},
        },
        "similarity": {"tfidf": {"type": "scripted", "script": {"source": TFIDF}}},
    },
    "mappings": {"properties": {
        **{z: ZONE for z in ZONES},
        "title_seg": SEG, "content_seg": SEG,
        "url": {"type": "keyword"}, "host": {"type": "keyword"}, "lang": {"type": "keyword"},
        "source": {"type": "keyword"},   # which crawl the page came from (scripts/merge_pages.py)
        "published": {"type": "date", "ignore_malformed": True},
        "pagerank": {"type": "float"}, "inlinks": {"type": "integer"}, "text_chars": {"type": "integer"},
    }},
}

# --------------------------------------------------------------------------- runs
DEFAULT_ZONE_WEIGHTS = {"title": 3.0, "h1": 2.0, "description": 1.5, "anchor": 1.5, "content": 1.0}
DEFAULT_PAGERANK_WEIGHT = 1.0


def load_weights():
    """Zone boosts and PageRank weight: fitted ones from weights.json if present, else defaults."""
    if os.path.exists(WEIGHTS_FILE):
        w = json.load(open(WEIGHTS_FILE, encoding="utf-8"))
        return {**DEFAULT_ZONE_WEIGHTS, **w.get("zones", {})}, w.get("pagerank", DEFAULT_PAGERANK_WEIGHT)
    return dict(DEFAULT_ZONE_WEIGHTS), DEFAULT_PAGERANK_WEIGHT


def runs():
    zones, pr = load_weights()
    return {
        "R1": {"desc": "VSM TF-IDF, title x2 (Ch04)", "sim": "vsm", "zones": {"title": 2, "content": 1},
               "combine": "best_fields"},
        "R2": {"desc": "BM25, title x2 (Ch07)", "sim": "bm25", "zones": {"title": 2, "content": 1},
               "combine": "best_fields"},
        "R3": {"desc": "BM25, weighted zones + anchors + word segmentation (Ch04 s.7)", "sim": "bm25",
               "zones": zones, "combine": "most_fields", "seg": True},
        "R4": {"desc": "R3 + PageRank quality g(d) (Ch04 s.5, Ch11)", "sim": "bm25", "zones": zones,
               "combine": "most_fields", "seg": True, "pagerank": pr},
        "R5": {"desc": "R4 + pseudo-relevance feedback (Ch06)", "sim": "bm25", "zones": zones,
               "combine": "most_fields", "seg": True, "pagerank": pr, "prf": 5},
    }


_segmenter = None


@functools.lru_cache(maxsize=4096)
def segment_query(q: str) -> str:
    return segment(q)


def segment(text: str) -> str:
    """Vietnamese word segmentation with pyvi ("tuyển sinh" -> "tuyển_sinh")."""
    global _segmenter
    if _segmenter is None:
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            from pyvi import ViTokenizer
        _segmenter = ViTokenizer.tokenize
    return _segmenter(text)


def build_query(q: str, run: dict, host: str | None = None) -> dict:
    suffix = ".vsm" if run["sim"] == "vsm" else ""
    fields = [f"{z}{suffix}^{w:g}" for z, w in run["zones"].items() if w > 0]
    should = [
        # word match (OR) for recall
        {"multi_match": {"query": q, "fields": fields, "type": run["combine"]}},
        # phrase bonus: "tuyển sinh" beats pages that only have "sinh" (Ch04 s.6 query parser)
        {"multi_match": {"query": q, "fields": fields, "type": "phrase", "boost": 2}},
    ]
    if run.get("seg"):
        seg_q = segment_query(q)
        if "_" in seg_q:  # only adds something when pyvi joined syllables into words
            seg_fields = [f"title_seg^{run['zones'].get('title', 1):g}", "content_seg"]
            should.append({"multi_match": {"query": seg_q, "fields": seg_fields, "type": "most_fields"}})
    query = {"bool": {"should": should, "minimum_should_match": 1}}
    if host:
        query["bool"]["filter"] = [{"term": {"host": host}}]
    if run.get("pagerank"):
        # score = text score + w * log10(1 + PageRank), PageRank scaled so the average page is 1
        query = {"function_score": {"query": query, "boost_mode": "sum", "functions": [
            {"field_value_factor": {"field": "pagerank", "modifier": "log1p", "missing": 1},
             "weight": run["pagerank"]}]}}
    return query


def search(q: str, run_name: str = "R4", k: int = 10, host: str | None = None, highlight=None,
           source=("title", "url", "host", "published", "content"), run: dict | None = None, offset: int = 0):
    """Run one query. Returns the ES hits object. `run` overrides RUNS[run_name] (used for fitting)."""
    run = run or runs()[run_name]
    query = build_query(q, run, host)
    if run.get("prf"):
        # Pseudo-relevance feedback (Rocchio-style): pages that look like the first-pass top n get a bonus.
        first = es("POST", f"/{INDEX}/_search", {"size": run["prf"], "_source": False, "query": query})
        like = [{"_index": INDEX, "_id": h["_id"]} for h in first["hits"]["hits"]]
        if like:
            query = {"bool": {"should": [query, {"more_like_this": {
                "fields": ["title", "content"], "like": like, "min_term_freq": 2, "min_doc_freq": 3,
                "max_query_terms": 25, "boost": 0.3}}], "minimum_should_match": 1}}
    body = {"size": k, "from": offset, "query": query, "_source": list(source) if source else False}
    if highlight:
        pre, post, encoder = highlight
        body["highlight"] = {"pre_tags": [pre], "post_tags": [post], "encoder": encoder,
                             "fields": {"content": {"fragment_size": 160, "number_of_fragments": 2},
                                        "title": {"number_of_fragments": 0}}}
    r = es("POST", f"/{INDEX}/_search", body)
    r["hits"]["took_ms"] = r.get("took")
    return r["hits"]


def suggest(prefix: str, n: int = 6) -> list[str]:
    """Autocomplete: distinct page titles that start with (or contain) the words typed so far."""
    if len(prefix.strip()) < 2:
        return []
    r = es("POST", f"/{INDEX}/_search", {"size": 40, "_source": ["title"], "query": {"bool": {"should": [
        {"match_phrase_prefix": {"title": {"query": prefix, "boost": 2}}},
        {"match_bool_prefix": {"title": {"query": prefix, "operator": "and"}}}]}}})
    out, seen = [], set()
    for h in r["hits"]["hits"]:
        t = " ".join((h["_source"].get("title") or "").split())
        if t and 4 <= len(t) <= 90 and fold(t) not in seen:
            seen.add(fold(t))
            out.append(t)
        if len(out) >= n:
            break
    return out


# --------------------------------------------------------------------------- text
def fold(s: str) -> str:
    """Lowercase and strip Vietnamese diacritics: "Tuyển sinh" -> "tuyen sinh"."""
    s = unicodedata.normalize("NFD", (s or "").lower().replace("đ", "d"))
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def terms(s: str) -> list[str]:
    return re.findall(r"\w+", fold(s))
