"""Evaluation (Ch05): pooling, metrics, significance, and fitting the zone weights (Ch04 s.7).

Metrics are the Ch05 ones: P@10, R-Precision, AP/MAP, nDCG@10 and MRR.

Workflow:
    python3 evaluate.py pool            # 1. union of the top 10 of every run -> eval/pool.json
    python3 search.py serve             # 2. judge every pooled page at http://localhost:8000/judge
    python3 evaluate.py fit             # 3. fit V3/V4 (zone weights g_i, pivot slope, phrase bonus, g(d) weight)
                                        #    on the TRAIN queries -> weights.json
    python3 evaluate.py pool            # 4. pool again: the fitted runs may rank new pages; judge those too
    python3 evaluate.py eval            # 5. metrics on the TEST queries -> eval/results.md
    python3 evaluate.py zone-g          # Ch04 closed-form g (title vs body) from your judgments

Files:
    eval/queries.tsv   qid, split (train/test), query, description of what counts as relevant
    eval/qrels.tsv     TREC qrels "qid 0 docid grade", grade 0 = not relevant, 1 = partly, 2 = answers it
    eval/runs/R*.tsv   TREC run files written by `eval` (top 100), usable with trec_eval too
"""
from __future__ import annotations

import argparse
import csv
import datetime
import json
import math
import os
import random

from common import (BASELINE_RUN, HERE, INDEX, WEIGHTS_FILE, es, load_vsm_weights, load_weights, normalized,
                    runs, search, terms)

EVAL = os.path.join(HERE, "eval")
QUERIES = os.path.join(EVAL, "queries.tsv")
QRELS = os.path.join(EVAL, "qrels.tsv")
POOL = os.path.join(EVAL, "pool.json")


# --------------------------------------------------------------------------- files
def read_queries(split=None):
    with open(QUERIES, encoding="utf-8") as f:
        qs = list(csv.DictReader(f, delimiter="\t"))
    return [q for q in qs if split in (None, "all", q["split"])]


def read_qrels():
    qrels = {}
    if os.path.exists(QRELS):
        for line in open(QRELS, encoding="utf-8"):
            parts = line.split()
            if len(parts) == 4:
                qrels.setdefault(parts[0], {})[parts[2]] = int(parts[3])
    return qrels


def write_qrels(qrels):
    tmp = QRELS + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for qid in sorted(qrels):
            for doc, g in sorted(qrels[qid].items()):
                f.write(f"{qid} 0 {doc} {g}\n")
    os.replace(tmp, QRELS)


def ranking(q, run_name=None, k=100, run=None):
    return [h["_id"] for h in search(q, run_name, k, source=None, run=run)["hits"]]


# --------------------------------------------------------------------------- metrics
def metrics(ranked, judged, k=10):
    """P@k, R-Precision, AP, nDCG@k (gain 2^g - 1), RR (Ch05). Unjudged pages count as not relevant."""
    rel = {d for d, g in judged.items() if g >= 1}
    p = sum(1 for d in ranked[:k] if d in rel) / k
    r_prec = sum(1 for d in ranked[:len(rel)] if d in rel) / len(rel) if rel else 0.0
    hits, ap = 0, 0.0
    for i, d in enumerate(ranked, 1):
        if d in rel:
            hits += 1
            ap += hits / i
    ap = ap / len(rel) if rel else 0.0
    dcg = sum((2 ** judged.get(d, 0) - 1) / math.log2(i + 1) for i, d in enumerate(ranked[:k], 1))
    ideal = sorted(judged.values(), reverse=True)[:k]
    idcg = sum((2 ** g - 1) / math.log2(i + 1) for i, g in enumerate(ideal, 1))
    rr = next((1 / i for i, d in enumerate(ranked, 1) if d in rel), 0.0)
    judged_at_k = sum(1 for d in ranked[:k] if d in judged) / k
    return {"P@10": p, "R-Prec": r_prec, "MAP": ap, "nDCG@10": dcg / idcg if idcg else 0.0, "MRR": rr, "judged@10": judged_at_k}


def mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def randomization_test(a, b, trials=10000, seed=0):
    """Two-sided paired randomization test on per-query scores (Ch05 significance)."""
    rnd = random.Random(seed)
    diffs = [x - y for x, y in zip(a, b)]
    observed = abs(sum(diffs))
    hits = sum(1 for _ in range(trials) if abs(sum(d if rnd.random() < 0.5 else -d for d in diffs)) >= observed)
    return (hits + 1) / (trials + 1)


def score_run(queries, qrels, run_name=None, run=None, metric=None):
    per_q = {q["qid"]: metrics(ranking(q["query"], run_name, run=run), qrels[q["qid"]]) for q in queries}
    return mean([m[metric] for m in per_q.values()]) if metric else per_q


def judged_queries(split):
    qrels = read_qrels()
    qs = [q for q in read_queries(split) if qrels.get(q["qid"])]
    return qs, qrels


# --------------------------------------------------------------------------- commands
def cmd_pool(a):
    pool = json.load(open(POOL, encoding="utf-8")) if os.path.exists(POOL) else {}
    qrels = read_qrels()
    total_new = 0
    for q in read_queries():
        docs = pool.get(q["qid"], [])
        for r in a.runs.split(","):
            for d in ranking(q["query"], r, a.depth):
                if d not in docs:
                    docs.append(d)
        pool[q["qid"]] = docs
        new = sum(1 for d in docs if d not in qrels.get(q["qid"], {}))
        total_new += new
        print(f"{q['qid']} {q['query'][:40]:<40} pool {len(docs):3d}, to judge {new:3d}")
    tmp = POOL + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(pool, f, indent=1)
    os.replace(tmp, POOL)
    print(f"\n{sum(len(v) for v in pool.values())} pooled pages, {total_new} not judged yet -> {POOL}")
    print("Judge them at /judge (python3 search.py serve)")


def cmd_eval(a):
    qs, qrels = judged_queries(a.split)
    if not qs:
        raise SystemExit("No judged queries yet: run `evaluate.py pool`, then judge at /judge.")
    os.makedirs(os.path.join(EVAL, "runs"), exist_ok=True)
    names = list(runs())
    per = {}
    for r in names:
        per[r] = {}
        with open(os.path.join(EVAL, "runs", f"{r}.tsv"), "w", encoding="utf-8") as f:
            for q in qs:
                ranked = ranking(q["query"], r)
                per[r][q["qid"]] = metrics(ranked, qrels[q["qid"]])
                hits = search(q["query"], r, 100, source=None)["hits"]
                for i, h in enumerate(hits, 1):
                    f.write(f"{q['qid']} Q0 {h['_id']} {i} {h['_score']:.4f} {r}\n")
    cols = ["P@10", "R-Prec", "MAP", "nDCG@10", "MRR", "judged@10"]
    base = a.baseline
    lines = [f"# Results on {len(qs)} {a.split} queries ({datetime.date.today()})", "",
             f"Unjudged pages count as not relevant; judged@10 shows how complete the judgments are. "
             f"p = paired randomization test on nDCG@10 against {base}.", "",
             "| Run | " + " | ".join(cols) + f" | p vs {base} |", "|" + " --- |" * (len(cols) + 2)]
    for r in names:
        row = [mean([m[c] for m in per[r].values()]) for c in cols]
        if r == base:
            p = "–"
        else:
            p = f"{randomization_test([per[r][q]['nDCG@10'] for q in per[r]], [per[base][q]['nDCG@10'] for q in per[r]]):.3f}"
        lines.append(f"| {r} {runs()[r]['desc']} | " + " | ".join(f"{x:.3f}" for x in row) + f" | {p} |")
    lines += ["", "## nDCG@10 per query", "", "| Query | " + " | ".join(names) + " |", "|" + " --- |" * (len(names) + 1)]
    for q in qs:
        lines.append(f"| {q['qid']} {q['query']} | " + " | ".join(f"{per[r][q['qid']]['nDCG@10']:.2f}" for r in names) + " |")
    out = os.path.join(EVAL, "results.md" if a.split == "test" else f"results_{a.split}.md")
    open(out, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print("\n".join(lines[:len(names) + 6]))
    print(f"\nfull table: {out}; TREC run files: eval/runs/")


def _save_weights(update: dict):
    w = json.load(open(WEIGHTS_FILE, encoding="utf-8")) if os.path.exists(WEIGHTS_FILE) else {}
    w.update(update)
    json.dump(w, open(WEIGHTS_FILE, "w", encoding="utf-8"), indent=1)


def cmd_fit(a):
    """Coordinate ascent for V3/V4 on the train queries, maximizing nDCG@10:
    zone weights g_i (kept summing to 1, Ch04 s.7), pivot slope (Ch04 s.3), phrase bonus,
    then the weight w of the static quality g(d) in the net score (Ch04 s.5)."""
    qs, qrels = judged_queries("train")
    if not qs:
        raise SystemExit("No judged train queries yet.")
    v = load_vsm_weights()
    base = dict(runs()["V3"])
    raw = {z: round(g * 10, 3) for z, g in v["zones"].items()}   # coordinate ascent on raw weights, normalized

    def score(zones, slope, phrase, g=0.0):
        run = dict(base, zones=normalized(zones), slope=slope, phrase=phrase, g=g)
        return score_run(qs, qrels, run=run, metric="nDCG@10")

    slope, phrase = v["slope"], v["phrase"]
    best = score(raw, slope, phrase)
    print(f"start g_i {normalized(raw)} slope {slope} phrase {phrase}: nDCG@10 = {best:.4f} on {len(qs)} train queries")
    for sweep in range(a.sweeps):
        for z in raw:
            if z == "content":
                continue  # only the ratios matter
            for val in [0, 0.5, 1, 2, 3, 5, 8]:
                trial = dict(raw, **{z: val})
                sc = score(trial, slope, phrase)
                if sc > best + 1e-6:
                    best, raw = sc, trial
                    print(f"  sweep {sweep + 1}: {z} = {val:g} -> {best:.4f}")
        for val in [1.0, 0.9, 0.75, 0.6, 0.5, 0.3]:
            sc = score(raw, val, phrase)
            if sc > best + 1e-6:
                best, slope = sc, val
                print(f"  sweep {sweep + 1}: slope = {val:g} -> {best:.4f}")
        for val in [0, 0.05, 0.1, 0.2, 0.4]:
            sc = score(raw, slope, val)
            if sc > best + 1e-6:
                best, phrase = sc, val
                print(f"  sweep {sweep + 1}: phrase = {val:g} -> {best:.4f}")
    g_best, g_score = 0.0, best
    for val in [0.05, 0.1, 0.2, 0.3, 0.5, 1.0]:
        sc = score(raw, slope, phrase, val)
        if sc > g_score + 1e-6:
            g_best, g_score = val, sc
    zones = {z: round(x, 4) for z, x in normalized(raw).items()}
    print(f"V3: g_i {zones} slope {slope} phrase {phrase} -> {best:.4f}; V4: w = {g_best} -> {g_score:.4f}")
    _save_weights({"vsm": {"zones": zones, "slope": slope, "phrase": phrase, "g": g_best,
                           "train_ndcg10_V3": round(best, 4), "train_ndcg10_V4": round(g_score, 4),
                           "train_queries": len(qs), "fitted": datetime.datetime.now().isoformat(timespec="seconds")}})
    print(f"saved {WEIGHTS_FILE}. V3 and V4 use it now. Run `evaluate.py pool` again and judge any new pages.")


def cmd_fit_bm25(a):
    """Hidden runs R3/R4 (BM25): coordinate ascent on the zone boosts, then the PageRank weight."""
    qs, qrels = judged_queries("train")
    if not qs:
        raise SystemExit("No judged train queries yet.")
    zones, _ = load_weights()
    base = dict(runs(include_hidden=True)["R3"])
    grid = [0, 0.5, 1, 1.5, 2, 3, 5, 8]

    def score(z, pr=0):
        run = dict(base, zones=z, pagerank=pr)
        return score_run(qs, qrels, run=run, metric="nDCG@10")

    best = score(zones)
    print(f"start {zones} nDCG@10 = {best:.4f} on {len(qs)} train queries")
    for sweep in range(a.sweeps):
        for z in zones:
            if z == "content":
                continue  # content stays 1: only the ratios matter
            for v in grid:
                trial = dict(zones, **{z: v})
                s = score(trial)
                if s > best + 1e-6:
                    best, zones = s, trial
                    print(f"  sweep {sweep + 1}: {z} = {v:g} -> {best:.4f}")
    pr_best, pr_score = 0, best
    for w in [0.5, 1, 2, 5, 10, 20, 50]:
        s = score(zones, w)
        if s > pr_score + 1e-6:
            pr_best, pr_score = w, s
    print(f"zones {zones} nDCG@10 = {best:.4f}; PageRank weight {pr_best} -> {pr_score:.4f}")
    _save_weights({"zones": zones, "pagerank": pr_best, "train_ndcg10_R3": round(best, 4),
                   "train_ndcg10_R4": round(pr_score, 4), "train_queries": len(qs),
                   "fitted": datetime.datetime.now().isoformat(timespec="seconds")})
    print(f"saved {WEIGHTS_FILE}. R3-R5 use it now.")


def cmd_zone_g(a):
    """Ch04 s.7: RSV = g*s_T + (1-g)*s_B with Boolean zone scores, g fitted in closed form."""
    qs, qrels = judged_queries(a.split)
    n = {k: 0 for k in ["00R", "00N", "01R", "01N", "10R", "10N", "11R", "11N"]}
    for q in qs:
        qt = set(terms(q["query"]))
        ids = list(qrels[q["qid"]])
        docs = es("POST", f"/{INDEX}/_mget?_source_includes=title,content", {"ids": ids})["docs"]
        for d in docs:
            if not d.get("found"):
                continue
            s_t = int(qt <= set(terms(d["_source"]["title"])))
            s_b = int(qt <= set(terms(d["_source"]["content"])))
            r = "R" if qrels[q["qid"]][d["_id"]] >= 1 else "N"
            n[f"{s_t}{s_b}{r}"] += 1
    print("s_T s_B   relevant  not relevant")
    for c in ["00", "01", "10", "11"]:
        print(f" {c[0]}   {c[1]}   {n[c + 'R']:9d} {n[c + 'N']:13d}")
    den = n["10R"] + n["10N"] + n["01R"] + n["01N"]
    if den:
        g = (n["10R"] + n["01N"]) / den
        print(f"\ng = (n10R + n01N) / (n10R + n10N + n01R + n01N) = "
              f"({n['10R']} + {n['01N']}) / {den} = {g:.3f}  -> title weight {g:.2f}, body {1 - g:.2f}")
    else:
        print("\nNo pairs where exactly one zone matches; g is undefined.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pool", help="pool the top pages of every run for judging")
    p.add_argument("--runs", default=",".join(runs()))
    p.add_argument("--depth", type=int, default=10)
    p = sub.add_parser("eval", help="P@10, R-Prec, MAP, nDCG@10, MRR per run + significance")
    p.add_argument("--split", default="test", choices=["train", "test", "all"])
    p.add_argument("--baseline", default=BASELINE_RUN)
    p = sub.add_parser("fit", help="fit V3/V4: zone weights, pivot slope, phrase bonus, g(d) weight")
    p.add_argument("--sweeps", type=int, default=2)
    p = sub.add_parser("fit-bm25", help="hidden runs: fit R3/R4 zone boosts and PageRank weight")
    p.add_argument("--sweeps", type=int, default=2)
    p = sub.add_parser("zone-g", help="closed-form g for title vs body (Ch04 s.7)")
    p.add_argument("--split", default="train", choices=["train", "test", "all"])
    a = ap.parse_args()
    {"pool": cmd_pool, "eval": cmd_eval, "fit": cmd_fit, "fit-bm25": cmd_fit_bm25, "zone-g": cmd_zone_g}[a.cmd](a)
