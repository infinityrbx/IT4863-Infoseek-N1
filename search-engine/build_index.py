"""Build the Elasticsearch index "hust" from the crawl.

    python3 build_index.py                         # full build (about 5-10 min, mostly word segmentation)
    python3 build_index.py --limit 2000 --no-seg   # quick trial

Input:  <crawler>/output/hust_pages.jsonl(.gz)   page text from the hust spider
        data/links.jsonl.gz                       link graph, from links_from_cache.py
Output: the "hust" index, and data/index_report.json (counts, duplicates, most linked-to pages)

Steps (each one is a report section):
  1. drop exact duplicates (same main text) and near duplicates (same title, MinHash Jaccard >= 0.9)
  2. collect anchor text of links pointing to each page (generic anchors like "Chi tiết" dropped)
  3. in-link count per page: distinct indexed pages linking to it (V4's static quality g(d), Ch04 s.5).
     and PageRank (Ch11) for runs R4/R5 (--no-pagerank skips it)
  4. Vietnamese word segmentation with pyvi for the *_seg fields
  5. bulk index
  6. cosine norms ||d|| per zone for SMART lnc.ltc (Ch04), from Elasticsearch's own term vectors

    python3 build_index.py --norms-only            # step 6 alone, on an index built with the lnc mapping
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import os
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor

import math

from common import ES, HERE, INDEX, SETTINGS, ZONES, es, fold, segment


def _crawler_dir():
    """The crawler checkout: ../crawler (folders side by side) or .. (search-engine inside the crawler repo)."""
    for d in (os.path.join(HERE, "..", "crawler"), os.path.join(HERE, "..")):
        if os.path.isdir(os.path.join(d, "ircrawler")):
            return os.path.abspath(d)
    raise SystemExit("Can't find the crawler (ircrawler/) next to or above search-engine/.")


CRAWLER = _crawler_dir()
sys.path.insert(0, CRAWLER)

from ircrawler.urlnorm import page_key  # noqa: E402

CRAWL = os.path.join(CRAWLER, "output", "hust_pages.jsonl")
LINKS = os.path.join(HERE, "data", "links.jsonl.gz")
REPORT = os.path.join(HERE, "data", "index_report.json")
GENERIC_ANCHORS = {"", "website", "chi tiết", "xem chi tiết", "xem thêm", "đọc thêm", "tại đây", "here",
                   "read more", "more", "home", "trang chủ", "next", "previous", "tiếp", "»", "«", "click here"}
VI_CHARS = re.compile(r"[ăâđêôơưạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ]", re.I)


def open_any(path):
    if not os.path.exists(path) and os.path.exists(path + ".gz"):
        path += ".gz"
    return gzip.open(path, "rt", encoding="utf-8") if path.endswith(".gz") else open(path, encoding="utf-8")


def doc_id(key: str) -> str:
    return hashlib.sha1(key.encode()).hexdigest()[:16]


def load_pages(path, limit=0):
    pages = {}
    for line in open_any(path):
        p = json.loads(line)
        if not (p.get("title") or p.get("text")):
            continue
        pages.setdefault(page_key(p["url"]), p)
        if limit and len(pages) >= limit:
            break
    # keep the shallowest, shortest URL when two pages are duplicates
    return dict(sorted(pages.items(), key=lambda kv: (int(kv[1].get("depth") or 0), len(kv[0]))))


def find_duplicates(pages, threshold=0.9):
    from datasketch import MinHash, MinHashLSH
    lsh = MinHashLSH(threshold=threshold, num_perm=128)
    by_hash, dup_of, sigs = {}, {}, {}   # dup_of: key -> (kept key, "exact" | "near", Jaccard)
    for key, p in pages.items():
        text = " ".join(fold(p.get("text") or "").split())
        if len(text) < 300:  # short pages share templates; too risky to merge
            continue
        h = hashlib.sha1(text.encode()).hexdigest()
        if h in by_hash:
            dup_of[key] = (by_hash[h], "exact", 1.0)
            continue
        by_hash[h] = key
        words = text.split()
        if len(words) < 100:
            continue
        m = MinHash(num_perm=128)
        m.update_batch([" ".join(words[i:i + 5]).encode() for i in range(len(words) - 4)])
        # near duplicate = similar text AND the same title. Pages whose text is mostly the
        # site menu (the extractor found no article) look alike but are different pages.
        title = fold(p.get("title") or "")
        near = [k for k in lsh.query(m) if fold(pages[k].get("title") or "") == title]
        if near:
            dup_of[key] = (near[0], "near", round(m.jaccard(sigs[near[0]]), 3))
        else:
            lsh.insert(key, m)
            sigs[key] = m
    return dup_of


def read_graph(path, keep, dup_of):
    """Edges between indexed pages + anchor texts per target page."""
    canon = lambda k: dup_of[k][0] if k in dup_of else k  # noqa: E731
    edges, anchors = set(), collections.defaultdict(collections.Counter)
    anchor_targets = collections.defaultdict(set)
    if not os.path.exists(path):
        print(f"  no {path}: run links_from_cache.py first; indexing without anchors and in-links")
        return edges, anchors
    for line in gzip.open(path, "rt", encoding="utf-8"):
        rec = json.loads(line)
        src = canon(rec["url"])
        for target, anchor in rec["links"]:
            tgt = canon(target)
            if tgt not in keep or tgt == src:
                continue
            if src in keep:
                edges.add((src, tgt))
            a = " ".join(anchor.split())
            if a.lower() not in GENERIC_ANCHORS and len(a) > 2:
                anchors[tgt][a] += 1
                anchor_targets[a].add(tgt)
    # an anchor used for more than 100 different pages ("Thông báo", "Tin tức") says nothing specific
    generic = {a for a, t in anchor_targets.items() if len(t) > 100}
    for tgt in anchors:
        for a in generic & anchors[tgt].keys():
            del anchors[tgt][a]
    return edges, anchors


def pagerank(nodes, edges, d=0.85, iters=50, tol=1e-9):
    """Power iteration; dangling pages spread their rank evenly. Returned scaled so the mean is 1."""
    idx = {n: i for i, n in enumerate(nodes)}
    n = len(nodes)
    out = collections.defaultdict(list)
    for s, t in edges:
        out[idx[s]].append(idx[t])
    pr = [1.0 / n] * n
    for _ in range(iters):
        dangling = sum(pr[i] for i in range(n) if i not in out)
        new = [(1 - d) / n + d * dangling / n] * n
        for s, ts in out.items():
            share = d * pr[s] / len(ts)
            for t in ts:
                new[t] += share
        delta = sum(abs(a - b) for a, b in zip(new, pr))
        pr = new
        if delta < tol:
            break
    return {node: pr[idx[node]] * n for node in nodes}


def seg_pair(args):
    title, text = args
    if not VI_CHARS.search((title or "") + (text or "")[:2000]):
        return "", ""  # English page: nothing to join
    return segment(title or ""), segment(text or "")


def cosine_norms(batch=100, log=print) -> int:
    """Store ||d|| = sqrt(sum_t (1 + log10 tf_t,d)^2) per zone in cos_norm.<zone> (lnc, Ch04 s.3).
    Term frequencies come from Elasticsearch's term vectors, so the terms are exactly those it scores."""
    ids, done, after = [], 0, None
    total = es("GET", f"/{INDEX}/_count")["count"]
    while True:
        body = {"size": 1000, "_source": False, "sort": [{"_doc": "asc"}], "query": {"match_all": {}}}
        if after:
            body["search_after"] = after
        hits = es("POST", f"/{INDEX}/_search", body)["hits"]["hits"]
        if not hits:
            break
        after = hits[-1]["sort"]
        ids += [h["_id"] for h in hits]
    for i in range(0, len(ids), batch):
        chunk = ids[i:i + batch]
        r = es("POST", f"/{INDEX}/_mtermvectors", {"ids": chunk, "parameters": {
            "fields": [f"{z}.lnc" for z in ZONES], "positions": False, "offsets": False, "term_statistics": False,
            "field_statistics": False}})
        lines = []
        for d in r["docs"]:
            norms = {}
            for f, tv in (d.get("term_vectors") or {}).items():
                z = f.removesuffix(".lnc")
                ss = sum((1 + math.log10(t["term_freq"])) ** 2 for t in tv.get("terms", {}).values())
                if ss:
                    norms[z] = round(math.sqrt(ss), 5)
            lines += [json.dumps({"update": {"_id": d["_id"]}}), json.dumps({"doc": {"cos_norm": norms}})]
        if lines:
            es("POST", f"/{INDEX}/_bulk", ("\n".join(lines) + "\n").encode())
        done += len(chunk)
        log(f"\r6. cosine norms {done}/{total}", end="", flush=True)
    es("POST", f"/{INDEX}/_refresh")
    log("")
    return done


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--crawl", default=CRAWL)
    ap.add_argument("--links", default=LINKS)
    ap.add_argument("--limit", type=int, default=0, help="index only the first N pages (trial)")
    ap.add_argument("--no-seg", action="store_true", help="skip pyvi word segmentation (faster)")
    ap.add_argument("--workers", type=int, default=os.cpu_count())
    ap.add_argument("--no-pagerank", dest="pagerank", action="store_false",
                    help="skip PageRank (Ch11), which runs R4/R5 use; every page then gets 1.0")
    ap.add_argument("--norms-only", action="store_true", help="only (re)compute the lnc cosine norms")
    args = ap.parse_args()
    t0 = time.time()
    if args.norms_only:
        cosine_norms()
        return

    pages = load_pages(args.crawl, args.limit)
    print(f"1. {len(pages)} pages read from {args.crawl}")
    dup_of = find_duplicates(pages)
    keep = [k for k in pages if k not in dup_of]
    keep_set = set(keep)
    kinds = collections.Counter(d[1] for d in dup_of.values())
    print(f"   dropped {kinds['exact']} exact and {kinds['near']} near duplicates, {len(keep)} pages left")

    edges, anchors = read_graph(args.links, keep_set, dup_of)
    inlinks = collections.Counter(t for _, t in edges)
    print(f"2. {len(edges)} links between indexed pages, anchor text for {len(anchors)} pages")
    if args.pagerank and edges:
        pr = pagerank(keep, edges)
        print(f"3. in-link counts and PageRank done ({time.time() - t0:.0f}s so far)")
    else:   # PageRank off: every page gets the mean value 1.0
        pr = {k: 1.0 for k in keep}
        print(f"3. in-link counts done; max {max(inlinks.values(), default=0)} pages link to one page")

    if args.no_seg:
        segs = [("", "")] * len(keep)
    else:
        print(f"4. word segmentation with pyvi on {args.workers} processes ...", flush=True)
        jobs = [(pages[k].get("title"), pages[k].get("text")) for k in keep]
        with ProcessPoolExecutor(args.workers) as ex:
            segs = list(ex.map(seg_pair, jobs, chunksize=50))
        print(f"   done ({time.time() - t0:.0f}s so far)")

    es("DELETE", f"/{INDEX}")
    es("PUT", f"/{INDEX}", SETTINGS)
    batch, errors = [], 0
    for i, (key, (title_seg, content_seg)) in enumerate(zip(keep, segs), 1):
        p = pages[key]
        meta = p.get("meta") or {}
        doc = {
            "url": p["url"], "host": p.get("host"), "source": p.get("source") or "crawl", "lang": (p.get("lang") or meta.get("lang") or "")[:2],
            "title": p.get("title") or "", "h1": " | ".join(p.get("h1") or []),
            "description": meta.get("description") or "",
            "anchor": " | ".join(a for a, _ in anchors.get(key, collections.Counter()).most_common(30)),
            "content": p.get("text") or "", "title_seg": title_seg, "content_seg": content_seg,
            "published": (p.get("publish_time") or {}).get("value"),
            "pagerank": round(pr[key], 4), "inlinks": inlinks[key], "text_chars": p.get("text_chars") or 0,
        }
        batch += [json.dumps({"index": {"_id": doc_id(key)}}), json.dumps(doc, ensure_ascii=False)]
        if len(batch) >= 1000 or i == len(keep):
            r = es("POST", f"/{INDEX}/_bulk", ("\n".join(batch) + "\n").encode())
            errors += sum(1 for it in r["items"] if it["index"].get("error"))
            batch = []
            print(f"\r5. indexed {i}/{len(keep)}", end="", flush=True)
    es("POST", f"/{INDEX}/_refresh")
    print(f"\n   {len(keep)} pages in index '{INDEX}' at {ES}, {errors} errors ({time.time() - t0:.0f}s so far)")
    cosine_norms()
    print(f"   done, {time.time() - t0:.0f}s total")

    top = sorted(keep, key=lambda k: -inlinks[k])[:20]
    os.makedirs(os.path.dirname(REPORT), exist_ok=True)
    json.dump({
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "input": os.path.basename(args.crawl),
        "pages_read": len(pages), "pages_indexed": len(keep), "index_errors": errors,
        "exact_duplicates": kinds["exact"], "near_duplicates": kinds["near"],
        "links_between_indexed_pages": len(edges), "pages_with_anchor_text": len(anchors),
        "pages_by_host": collections.Counter(pages[k].get("host") for k in keep).most_common(),
        "pages_by_source": collections.Counter(pages[k].get("source") or "crawl" for k in keep).most_common(),
        "top_inlinks": [{"url": pages[k]["url"], "title": pages[k].get("title"), "inlinks": inlinks[k]}
                        for k in top],
        "duplicates": [{"url": pages[k]["url"], "duplicate_of": pages[v]["url"], "kind": kind, "jaccard": score}
                       for k, (v, kind, score) in dup_of.items()],
    }, open(REPORT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"   report: {REPORT}")


if __name__ == "__main__":
    main()
