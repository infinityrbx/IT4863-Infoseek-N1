"""Shared pieces: Elasticsearch access, index settings, and the ranking runs.

Every ranking idea is one entry in runs(), so search.py, the web UI and evaluate.py all rank
the same way. The main runs use methods from lecture chapters 4 (term weighting, vector space model)
and 5 (evaluation): V1-V4 are SMART lnc.ltc cosine scoring with
pivoted length normalization, weighted zone scoring, a phrase-first query parser and the static
quality net score g(d) + sim(q, d). The earlier runs R1-R5 (BM25 from Ch07, PageRank feedback
from Ch06) are listed after them; INFOSEEK_ALL_RUNS=0 hides them again.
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

# SMART lnc.ltc (Ch04 s.3), the per-term part: document weight 1 + log10(tf) (l, n), query weight
# idf = log10(N/df) (t); the query tf is 1 for each query word. The cosine (c) normalizations are
# applied in build_query: ||d|| is stored per zone at index time (cos_norm.<zone>), ||q|| is
# computed per query from the same df.
LNC_WEIGHT = "return query.boost * Math.log10((field.docCount + 0.0) / term.docFreq);"
LNC_TF = "return weight * (1.0 + Math.log10(doc.freq));"

# Each zone is indexed three times: BM25 (the ES default) on the field itself, the old scripted
# TF-IDF on <field>.vsm (run R1), and SMART lnc.ltc on <field>.lnc (runs V1-V4).
ZONE = {"type": "text", "analyzer": "vi",
        "fields": {"vsm": {"type": "text", "analyzer": "vi", "similarity": "tfidf"},
                   "lnc": {"type": "text", "analyzer": "vi_lnc", "similarity": "lnc_ltc"}}}
SEG = {"type": "text", "analyzer": "vi"}  # pyvi output: "tuyển_sinh" stays one token
ZONES = ["title", "h1", "description", "anchor", "content"]

SETTINGS = {
    "settings": {
        "number_of_shards": 1,          # one shard, so df and idf are exact
        "number_of_replicas": 0,
        "analysis": {
            "filter": {"vi_fold": {"type": "asciifolding", "preserve_original": True}},
            "analyzer": {"vi": {"tokenizer": "standard", "filter": ["lowercase", "vi_fold"]},
                         # one term per word ("học" -> "hoc"), so each word is one vector dimension. "vi" keeps
                         # both forms at one position, which Elasticsearch scores as one synonym term.
                         "vi_lnc": {"tokenizer": "standard", "filter": ["lowercase", "asciifolding"]}},
        },
        "similarity": {"tfidf": {"type": "scripted", "script": {"source": TFIDF}},
                       "lnc_ltc": {"type": "scripted", "weight_script": {"source": LNC_WEIGHT},
                                   "script": {"source": LNC_TF}}},
    },
    "mappings": {"properties": {
        **{z: ZONE for z in ZONES},
        "title_seg": SEG, "content_seg": SEG,
        "url": {"type": "keyword"}, "host": {"type": "keyword"}, "lang": {"type": "keyword"},
        "source": {"type": "keyword"},   # which crawl the page came from (scripts/merge_pages.py)
        "published": {"type": "date", "ignore_malformed": True},
        "pagerank": {"type": "float"}, "inlinks": {"type": "integer"}, "text_chars": {"type": "integer"},
        # ||d|| = sqrt(sum over terms of (1 + log10 tf)^2) per zone, for lnc cosine normalization
        "cos_norm": {"properties": {z: {"type": "float"} for z in ZONES}},
    }},
}

# --------------------------------------------------------------------------- runs
DEFAULT_ZONE_WEIGHTS = {"title": 3.0, "h1": 2.0, "description": 1.5, "anchor": 1.5, "content": 1.0}
DEFAULT_PAGERANK_WEIGHT = 1.0
# Ch04 weighted zone scoring: RSV(d, q) = sum_i g_i * s_i(d, q) with g_1 + ... + g_Z = 1
DEFAULT_ZONE_G = {"title": 0.3, "h1": 0.15, "description": 0.1, "anchor": 0.15, "content": 0.3}
DEFAULT_VSM = {"zones": DEFAULT_ZONE_G, "slope": 0.75, "phrase": 0.1, "g": 0.2}
# All runs are equal options for comparison. FIRST_RUN is only what a search uses when no run is
# named (the first in the list), not a recommended one.
FIRST_RUN = "V1"
BASELINE_RUN = "V1"


def _weights_file() -> dict:
    return json.load(open(WEIGHTS_FILE, encoding="utf-8")) if os.path.exists(WEIGHTS_FILE) else {}


def load_weights():
    """Zone boosts and PageRank weight of the BM25 runs R3-R5: fitted (weights.json) or defaults."""
    w = _weights_file()
    return {**DEFAULT_ZONE_WEIGHTS, **w.get("zones", {})}, w.get("pagerank", DEFAULT_PAGERANK_WEIGHT)


def normalized(zones: dict) -> dict:
    """Zone weights g_i scaled to sum to 1 (Ch04 s.7)."""
    total = sum(v for v in zones.values() if v > 0)
    return {z: v / total for z, v in zones.items() if v > 0} if total else dict(DEFAULT_ZONE_G)


def load_vsm_weights() -> dict:
    """Parameters of V3/V4: zone weights g_i, pivot slope, phrase bonus, net-score weight of g(d)."""
    v = {**DEFAULT_VSM, **_weights_file().get("vsm", {})}
    v["zones"] = normalized({**DEFAULT_ZONE_G, **v["zones"]})
    return v


def runs(include_hidden: bool | None = None):
    """The ranking runs: the Ch04 VSM runs V1-V4, then the earlier runs R1-R5.
    INFOSEEK_ALL_RUNS=0 (or include_hidden=False) lists only V1-V4."""
    if include_hidden is None:
        include_hidden = os.environ.get("INFOSEEK_ALL_RUNS", "1") != "0"
    v = load_vsm_weights()
    visible = {
        "V1": {"desc": "Độ tương tự cosine SMART lnc.ltc, tiêu đề + nội dung", "sim": "lnc",
               "zones": {"title": 0.3, "content": 0.7}, "slope": 1.0},
        "V2": {"desc": "V1 + chuẩn hóa độ dài có điểm xoay (pivoted)", "sim": "lnc",
               "zones": {"title": 0.3, "content": 0.7}, "slope": 0.75},
        "V3": {"desc": "Tính điểm theo miền có trọng số lnc.ltc, 5 miền + bộ phân tích truy vấn ưu tiên cụm từ",
               "sim": "lnc", "zones": v["zones"], "slope": v["slope"], "phrase": v["phrase"]},
        "V4": {"desc": "V3 + điểm chất lượng tĩnh theo số liên kết đến: net-score = sim(q, d) + w·g(d)", "sim": "lnc",
               "zones": v["zones"], "slope": v["slope"], "phrase": v["phrase"], "g": v["g"]},
    }
    if not include_hidden:
        return visible
    return {**visible, **hidden_runs()}


def all_runs():
    return runs(include_hidden=True)


def hidden_runs():
    """Earlier runs outside chapters 4-5 (BM25, PageRank, feedback). Listed unless INFOSEEK_ALL_RUNS=0."""
    zones, pr = load_weights()
    return {
        "R1": {"desc": "VSM TF-IDF, title x2", "sim": "vsm", "zones": {"title": 2, "content": 1},
               "combine": "best_fields"},
        "R2": {"desc": "BM25, title x2", "sim": "bm25", "zones": {"title": 2, "content": 1},
               "combine": "best_fields"},
        "R3": {"desc": "BM25, weighted zones + anchors + word segmentation", "sim": "bm25",
               "zones": zones, "combine": "most_fields", "seg": True},
        "R4": {"desc": "R3 + PageRank quality g(d)", "sim": "bm25", "zones": zones,
               "combine": "most_fields", "seg": True, "pagerank": pr},
        "R5": {"desc": "R4 + pseudo-relevance feedback", "sim": "bm25", "zones": zones,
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


# --------------------------------------------------------------------------- lnc.ltc (Ch04)
_stats_cache: dict = {}


def _cached(key, fn, ttl=600):
    import time
    hit = _stats_cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    val = fn()
    _stats_cache[key] = (time.time(), val)
    return val


def collection_stats() -> dict:
    """Per zone: pivot = average ||d|| over documents that have the zone; and the largest in-link count."""
    def fetch():
        aggs = {z: {"avg": {"field": f"cos_norm.{z}"}} for z in ZONES}
        aggs["in_max"] = {"max": {"field": "inlinks"}}
        r = es("POST", f"/{INDEX}/_search", {"size": 0, "aggs": aggs})["aggregations"]
        return {"pivot": {z: r[z]["value"] or 1.0 for z in ZONES}, "in_max": r["in_max"]["value"] or 1.0}
    return _cached("stats", fetch)


@functools.lru_cache(maxsize=2048)
def query_norms(q: str, zones: tuple) -> dict:
    """||q|| per zone for the ltc query vector: sqrt(sum over query terms of (idf_t)^2), idf = log10(N/df).
    Terms no page contains are left out (they match nothing). The query is analyzed like the pages."""
    import math
    tv = es("POST", f"/{INDEX}/_termvectors", {"doc": {z: q for z in zones}, "fields": [f"{z}.lnc" for z in zones],
                                                 "term_statistics": True, "field_statistics": True,
                                                 "positions": False, "offsets": False})
    out = {}
    for z in zones:
        f = tv.get("term_vectors", {}).get(f"{z}.lnc") or {}
        n = (f.get("field_statistics") or {}).get("doc_count") or 0
        ss = 0.0
        for t in (f.get("terms") or {}).values():
            df = t.get("doc_freq") or 0
            if df and n:
                ss += ((1 + math.log10(t.get("term_freq", 1))) * math.log10(n / df)) ** 2
        out[z] = math.sqrt(ss)
    return out


NORM_SCRIPT = ("double n = doc[params.f].size() == 0 ? params.piv : doc[params.f].value;"
               " return _score / Math.max(1e-9, params.slope * n + (1 - params.slope) * params.piv);")


def build_lnc_query(q: str, run: dict, host: str | None = None) -> dict:
    """RSV(d, q) = sum_i g_i * cos_i(d, q) over zones, cos = lnc.ltc with cosine or pivoted normalization
    (1 / (slope * ||d|| + (1 - slope) * pivot)); + phrase bonus; + w * g(d) for the net score."""
    zones = {z: g for z, g in run["zones"].items() if g > 0}
    qn = query_norms(q, tuple(sorted(zones)))
    slope = run.get("slope", 1.0)
    pivot = collection_stats()["pivot"] if slope != 1.0 else {z: 1.0 for z in zones}
    should = []
    for z, g in zones.items():
        if qn.get(z, 0) <= 0:
            continue
        should.append({"script_score": {
            "query": {"match": {f"{z}.lnc": q}},
            "script": {"source": NORM_SCRIPT, "params": {"f": f"cos_norm.{z}", "slope": slope, "piv": pivot[z]}},
            "boost": g / qn[z]}})
    if run.get("phrase"):
        # query parser (Ch04 s.6): the whole query as a phrase first; pages with it get a fixed bonus
        should.append({"constant_score": {"filter": {"multi_match": {
            "query": q, "fields": [z for z in ("title", "content") if z in zones] or list(zones), "type": "phrase"}},
            "boost": run["phrase"]}})
    if not should:   # no query word occurs anywhere
        should.append({"match_none": {}})
    query = {"bool": {"should": should, "minimum_should_match": 1}}
    if host:
        query["bool"]["filter"] = [{"term": {"host": host}}]
    if run.get("g"):
        # net-score(d, q) = sim(q, d) + w * g(d) (Ch04 s.5). The static quality g(d) is the page's
        # in-link count (distinct indexed pages linking to it), log-scaled to [0, 1]:
        # g(d) = log(1 + inlinks) / log(1 + max inlinks)
        query = {"script_score": {"query": query, "script": {
            "source": "double n = doc['inlinks'].size() == 0 ? 0 : doc['inlinks'].value;"
                      " return _score + params.w * Math.log1p(n) / Math.log1p(params.in_max);",
            "params": {"w": run["g"], "in_max": collection_stats()["in_max"]}}}}
    return query


def build_query(q: str, run: dict, host: str | None = None) -> dict:
    if run["sim"] == "lnc":
        return build_lnc_query(q, run, host)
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


def search(q: str, run_name: str = FIRST_RUN, k: int = 10, host: str | None = None, highlight=None,
           source=("title", "url", "host", "published", "content"), run: dict | None = None, offset: int = 0):
    """Run one query. Returns the ES hits object. `run` overrides RUNS[run_name] (used for fitting)."""
    run = run or all_runs()[run_name]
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


# Title suggestions as you type (API and UI dropdown). On by default; they are ordered by
# Elasticsearch's BM25, which is outside lecture chapters 4-5, so INFOSEEK_SUGGEST=0 turns them off.
SUGGEST_ENABLED = os.environ.get("INFOSEEK_SUGGEST", "1") != "0"


def suggest(prefix: str, n: int = 6) -> list[str]:
    """Autocomplete: distinct page titles that start with (or contain) the words typed so far.
    Returns [] while suggestions are off (SUGGEST_ENABLED)."""
    if not SUGGEST_ENABLED or len(prefix.strip()) < 2:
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
