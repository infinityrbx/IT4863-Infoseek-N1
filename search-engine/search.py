"""Search the "hust" index from the terminal, or serve the web UI.

    python3 search.py "điểm chuẩn 2025"              # run V1 (first in the list), top 10
    python3 search.py "hoc phi" --run V1 -k 5         # any run V1-V4 (chapter 4 vector space model)
    python3 search.py "hoc phi" --run R2   # the earlier BM25 runs R1-R5 (INFOSEEK_ALL_RUNS=0 hides them)
    python3 search.py "hoc phi" --compare             # top 5 of every run side by side
    python3 search.py "tuyenr sinh"                   # prints "Ý bạn là: tuyển sinh" above the results
    python3 search.py serve [PORT]                    # http://localhost:8000 (search) and /judge (relevance judging)
    INFOSEEK_BIND=0.0.0.0 python3 search.py serve     # listen on every network interface (server deploy)
"""
from __future__ import annotations

import argparse
import hmac
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import common
import evaljobs
from common import FIRST_RUN, HERE, INDEX, es, runs, search, suggest

EVAL = os.path.join(HERE, "eval")
ANSI = ("\033[1;33m", "\033[0m", "default")


def show(q, run, k, host=None):
    hits = search(q, run, k, host, highlight=ANSI)
    fix = common.did_you_mean(q)
    if fix:
        print("\nÝ bạn là: " + "".join(f"{ANSI[0]}{t}{ANSI[1]}" if f else t for t, f in fix["parts"]))
    print(f"\n=== {run} ({runs()[run]['desc']})  '{q}'  {hits['total']['value']} hits")
    for h in hits["hits"]:
        s, hl = h["_source"], h.get("highlight", {})
        title = hl.get("title", [s.get("title") or "(no title)"])[0]
        print(f"{h['_score']:8.2f}  {title}\n          {s['url']}\n          {(' … '.join(hl.get('content', [])) or s.get('content', '')[:200].replace(chr(10), ' '))[:300]}")


def compare(q, k=5):
    cols = {r: [h["_source"]["title"][:38] or h["_source"]["url"][-38:] for h in search(q, r, k)["hits"]]
            for r in runs()}
    print(f"\n'{q}'\n" + " | ".join(f"{r:<38}" for r in cols))
    for i in range(k):
        print(" | ".join(f"{(c[i] if i < len(c) else ''):<38}" for c in cols.values()))


# --------------------------------------------------------------------------- judging data
def read_queries():
    from evaluate import read_queries as rq
    return rq()


def read_qrels():
    from evaluate import read_qrels as rq
    return rq()


def save_judgment(qid, docid, grade):
    from evaluate import write_qrels
    qrels = read_qrels()
    qrels.setdefault(qid, {})[docid] = int(grade)
    write_qrels(qrels)


def pool_for(qid):
    path = os.path.join(EVAL, "pool.json")
    pool = json.load(open(path, encoding="utf-8")).get(qid, []) if os.path.exists(path) else []
    if not pool:
        return []
    docs = es("POST", f"/{INDEX}/_mget", {"ids": pool})["docs"]
    judged = read_qrels().get(qid, {})
    return [{"id": d["_id"], "title": d["_source"]["title"], "url": d["_source"]["url"],
             "snippet": d["_source"]["content"][:400], "grade": judged.get(d["_id"])}
            for d in docs if d.get("found")]


def serve(port=8000, bind=None):
    # 127.0.0.1 by default: the judging API can write eval/qrels.tsv, so only expose it on purpose
    bind = bind or os.environ.get("INFOSEEK_BIND", "127.0.0.1")
    pages = {"/": "ui.html", "/judge": "judge.html", "/logo.svg": "logo.svg"}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, body, ctype="application/json"):
            body = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urlparse(self.path)
            p = {k: v[0] for k, v in parse_qs(u.query).items()}
            if u.path in pages:
                ctype = "image/svg+xml" if u.path.endswith(".svg") else "text/html; charset=utf-8"
                body = open(os.path.join(HERE, pages[u.path]), "rb").read()
                if u.path == "/judge":   # only this password-protected page carries the job token
                    body = body.replace(b"__JUDGE_TOKEN__", evaljobs.TOKEN.encode())
                return self.send(body, ctype)
            if u.path == "/api/search":
                q = p.get("q", "").strip()
                if not q:
                    return self.send(None)
                # encoder=html escapes page text, so only our <mark> tags are HTML
                run = p.get("run", FIRST_RUN)
                if run not in runs():
                    return self.send_error(400, f"unknown run {run}")
                return self.send(search(q, run, int(p.get("k", 10)), p.get("host") or None,
                                        highlight=("<mark>", "</mark>", "html"), offset=int(p.get("from", 0))))
            if u.path == "/api/features":   # what the UI should show
                return self.send({"suggest": common.SUGGEST_ENABLED, "spell": common.SPELL_ENABLED})
            if u.path == "/api/spell":   # "Ý bạn là": a corrected query or null; never fails the search
                q = p.get("q", "").strip()
                return self.send(common.did_you_mean(q[:200]) if q else None)
            if u.path == "/api/suggest":   # on unless INFOSEEK_SUGGEST=0 (see common.SUGGEST_ENABLED)
                if not common.SUGGEST_ENABLED:
                    return self.send_error(404, "title suggestions are off")
                return self.send(suggest(p.get("q", "")))
            if u.path == "/api/runs":
                return self.send({r: v["desc"] for r, v in runs().items()})
            if u.path == "/api/hosts":
                agg = es("POST", f"/{INDEX}/_search", {"size": 0, "aggs": {
                    "h": {"terms": {"field": "host", "size": 200}}}})["aggregations"]["h"]["buckets"]
                return self.send([[b["key"], b["doc_count"]] for b in agg])
            if u.path == "/api/sources":   # pages per crawl the index was built from
                agg = es("POST", f"/{INDEX}/_search", {"size": 0, "aggs": {
                    "s": {"terms": {"field": "source", "size": 50, "missing": "crawl"}}}})["aggregations"]["s"]["buckets"]
                return self.send([[b["key"], b["doc_count"]] for b in agg])
            if u.path == "/api/queries":
                qrels = read_qrels()
                return self.send([dict(q, judged=len(qrels.get(q["qid"], {}))) for q in read_queries()])
            if u.path == "/api/pool":
                return self.send(pool_for(p.get("qid", "")))
            if u.path == "/api/judge/job":
                if not self.token_ok():
                    return self.send_error(403, "bad token")
                return self.send(evaljobs.status(p.get("split", "test")))
            self.send_error(404)

        def token_ok(self):
            # same-origin only, and the token that only the /judge page knows
            origin = self.headers.get("Origin")
            if origin and urlparse(origin).netloc != self.headers.get("Host"):
                return False
            return hmac.compare_digest(self.headers.get("X-Token", ""), evaljobs.TOKEN)

        def do_POST(self):
            u = urlparse(self.path)
            if u.path == "/api/judge/job":   # start pool, fit or eval in the background
                if not self.token_ok():
                    return self.send_error(403, "bad token")
                n = int(self.headers.get("Content-Length", 0))
                j = json.loads(self.rfile.read(n) or b"{}")
                try:
                    return self.send(evaljobs.start(j.get("job", ""), j.get("split", "test")))
                except ValueError as e:
                    return self.send_error(400, str(e))
                except RuntimeError as e:
                    return self.send_error(409, str(e))
            if u.path == "/api/judge":
                n = int(self.headers.get("Content-Length", 0))
                j = json.loads(self.rfile.read(n))
                save_judgment(j["qid"], j["id"], j["grade"])
                return self.send({"ok": True})
            self.send_error(404)

    print(f"Infoseek on {bind}:{port}   (judging page: /judge)", flush=True)
    ThreadingHTTPServer((bind, port), H).serve_forever()


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "serve":
        serve(int(sys.argv[2]) if len(sys.argv) > 2 else 8000)
        sys.exit()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("query", nargs="+")
    ap.add_argument("--run", default=FIRST_RUN, choices=list(runs()))
    ap.add_argument("-k", type=int, default=10)
    ap.add_argument("--host", help="only pages from this host, e.g. ts.hust.edu.vn")
    ap.add_argument("--compare", action="store_true", help="top 5 of every run side by side")
    a = ap.parse_args()
    q = " ".join(a.query)
    compare(q) if a.compare else show(q, a.run, a.k, a.host)
