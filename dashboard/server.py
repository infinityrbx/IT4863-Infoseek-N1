"""Crawler dashboard: browse and analyse crawl outputs, start/pause/stop crawls, edit topics.

    python dashboard/server.py [--port 8089] [--bind 127.0.0.1]      (from the crawler folder)

It listens on 127.0.0.1 only unless told otherwise: it can start crawls and rebuild the search
index, so put it behind a password (Caddy basic_auth, see deploy/README.md) before exposing it.
Every POST must carry the page's X-Token header, so another website can't drive it from your browser.
All URLs in the page are relative, so it works at / locally and at /crawler/ behind Caddy.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

import data  # noqa: E402
import runs  # noqa: E402

TOKEN = os.environ.get("DASHBOARD_TOKEN") or secrets.token_urlsafe(24)


def spiders_info():
    return {"spiders": {s: list(a) for s, a in runs.SPIDERS.items()}, "limits": list(runs.LIMITS) + ["cache"]}


GET = {
    "/api/datasets": lambda p: data.list_datasets(),
    "/api/analysis": lambda p: data.analysis(p["ds"]),
    "/api/pages": lambda p: data.browse(p["ds"], p.get("q", ""), p.get("host", ""), p.get("depth", ""),
                                        p.get("status", ""), p.get("lang", ""), p.get("flag", ""),
                                        p.get("sort", "line"), p.get("offset", 0), p.get("limit", 50)),
    "/api/page": lambda p: data.page(p["ds"], int(p["i"])),
    "/api/coverage": lambda p: data.coverage(p["ds"], p.get("sitemap", "output/sitemap_urls.jsonl")),
    "/api/runs": lambda p: {"runs": runs.list_runs(), "current": (runs.current() or {}).get("id"),
                            "index_input": runs.index_input()},
    # not "/api/log": ad and privacy blockers (EasyPrivacy) drop requests to URLs like that
    "/api/joboutput": lambda p: runs.log_tail(p["id"], p.get("offset", 0)),
    "/api/spiders": lambda p: spiders_info(),
    "/api/subdomains": lambda p: data.subdomains(p.get("ds", "")),
    "/api/index_report": lambda p: data.index_report(),
    "/api/topics": lambda p: runs.list_topics(),
    "/api/topic": lambda p: {"name": p["name"], "text": runs.read_topic(p["name"])},
}

POST = {
    "/api/start": lambda j: runs.start(j.get("spider"), j.get("args"), j.get("limits"), j.get("note", "")),
    "/api/pause": lambda j: runs.signal_run(j["id"], "pause"),
    "/api/stop": lambda j: runs.signal_run(j["id"], "stop"),
    "/api/kill": lambda j: runs.signal_run(j["id"], "kill"),
    "/api/resume": lambda j: runs.resume(j["id"]),
    "/api/delete": lambda j: runs.delete(j["id"]) or {"ok": True},
    "/api/promote": lambda j: runs.promote(j["id"]),
    "/api/reindex": lambda j: runs.reindex(),
    "/api/discover": lambda j: runs.discover(),
    "/api/merge": lambda j: runs.merge(j.get("datasets")),
    "/api/promote_ds": lambda j: runs.promote_dataset(j.get("ds", "")),
    "/api/topic/check": lambda j: runs.check_topic(j.get("text", "")),
    "/api/topic/save": lambda j: runs.save_topic(j.get("name", ""), j.get("text", "")),
}


class Handler(BaseHTTPRequestHandler):
    server_version = "crawler-dashboard"

    def log_message(self, fmt, *a):
        if os.environ.get("DASHBOARD_ACCESS_LOG"):
            super().log_message(fmt, *a)

    def send(self, body, ctype="application/json", code=200, headers=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _route(self):
        u = urlparse(self.path)
        path = "/" + u.path.lstrip("/").removeprefix("crawler/").removeprefix("crawler")
        if not path.startswith("/"):
            path = "/" + path
        return path, {k: v[0] for k, v in parse_qs(u.query).items()}

    def _call(self, fn, arg):
        try:
            return self.send(fn(arg))
        except (ValueError, KeyError, RuntimeError, FileNotFoundError) as e:
            msg = f"missing parameter {e}" if isinstance(e, KeyError) else str(e)
            return self.send({"error": msg}, code=400)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self.send({"error": f"{type(e).__name__}: {e}"}, code=500)

    def do_GET(self):
        path, p = self._route()
        if path in ("/", "/index.html"):
            page = (HERE / "index.html").read_text(encoding="utf-8").replace("__TOKEN__", TOKEN)
            return self.send(page.encode(), "text/html; charset=utf-8")
        if path == "/api/crawl_state":   # for laptops: python -m scrapy crawl hust -a state=crawl_state.txt.gz
            try:
                body = runs.crawl_state().read_bytes()
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                return self.send({"error": f"{type(e).__name__}: {e}"}, code=500)
            return self.send(body, "application/gzip",
                             headers={"Content-Disposition": 'attachment; filename="crawl_state.txt.gz"'})
        if path in GET:
            return self._call(GET[path], p)
        self.send({"error": "not found"}, code=404)

    def do_POST(self):
        path, _ = self._route()
        if not secrets.compare_digest(self.headers.get("X-Token", ""), TOKEN):
            return self.send({"error": "missing or wrong X-Token (reload the page)"}, code=403)
        origin = self.headers.get("Origin")
        if origin and urlparse(origin).netloc != self.headers.get("X-Forwarded-Host", self.headers.get("Host")):
            return self.send({"error": "cross-origin request refused"}, code=403)
        n = int(self.headers.get("Content-Length") or 0)
        if path == "/api/import":   # raw body: a pages file crawled on another machine
            name = parse_qs(urlparse(self.path).query).get("name", [""])[0]
            return self._call(lambda _: runs.save_import(name, self.rfile, n), None)
        if path not in POST:
            return self.send({"error": "not found"}, code=404)
        if n > 200_000:
            return self.send({"error": "request too large"}, code=413)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self.send({"error": "body must be JSON"}, code=400)
        return self._call(POST[path], body)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=int(os.environ.get("DASHBOARD_PORT", 8089)))
    ap.add_argument("--bind", default=os.environ.get("DASHBOARD_BIND", "127.0.0.1"))
    a = ap.parse_args()
    os.chdir(data.CRAWLER)
    runs.recover()
    data.warm()
    print(f"Crawler dashboard on http://{a.bind}:{a.port}/  (crawler folder: {data.CRAWLER})", flush=True)
    ThreadingHTTPServer((a.bind, a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
