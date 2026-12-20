"""Start, pause, resume and stop crawls (and the index rebuild) from the dashboard.

Every job gets a folder output/runs/<id>/ with:
    run.json      what was started, by which command, and its state
    crawl.log     Scrapy's log (or build_index.py's output)
    pages.jsonl   the items (crawls only)
    <spider>_summary.json, <spider>_skipped.json   written by the spider when it closes
    job/          Scrapy JOBDIR, so a paused crawl can be resumed

Only one job runs at a time. The politeness settings in ircrawler/settings.py can't be
changed from here: the only settings a job accepts are a page limit, a time limit and the HTTP cache.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from data import CRAWLER, OUTPUT, RUNS

SEARCH_ENGINE = Path(os.environ.get("INFOSEEK_SEARCH_ENGINE", CRAWLER.parent / "search-engine"))

URLS = re.compile(r"^https?://[A-Za-z0-9.-]+(?::\d+)?(?:/[^\s,]*)?$")
DOMAIN = re.compile(r"^[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")

# spider -> {arg: kind}. kinds: urls (comma-separated), domains, flag (0/1), int
SPIDERS = {
    "hust": {"start": "urls", "domains": "domains", "include_subdomains": "flag", "max_pages_per_host": "int"},
    "site_count": {"start": "urls", "domains": "domains", "include_subdomains": "flag", "max_depth": "int",
                   "max_pages_per_host": "int"},
    "sitemap_urls": {"site": "urls"},
}
# Hosts that block this server's IP: crawls started here never request them (they are crawled from a
# laptop and uploaded instead). Comma-separated; INFOSEEK_SERVER_BLOCKED_HOSTS="" turns it off.
SERVER_BLOCKED_HOSTS = os.environ.get("INFOSEEK_SERVER_BLOCKED_HOSTS", "ts.hust.edu.vn")
LIMITS = {"pages": "CLOSESPIDER_PAGECOUNT", "minutes": "CLOSESPIDER_TIMEOUT"}
STATE_FILE = "crawl_state.txt.gz"   # limits.skip_known: the run's own snapshot of what is already crawled

_lock = threading.Lock()
_procs: dict[str, subprocess.Popen] = {}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _check(kind: str, value: str) -> str:
    value = str(value).strip()
    if kind == "urls":
        parts = [u.strip() for u in value.split(",") if u.strip()]
        if not parts or not all(URLS.match(u) for u in parts):
            raise ValueError(f"not a list of http(s) URLs: {value[:80]}")
        return ",".join(parts)
    if kind == "domains":
        parts = [d.strip().lower() for d in value.split(",") if d.strip()]
        if not parts or not all(DOMAIN.match(d) for d in parts):
            raise ValueError(f"not a list of domains: {value[:80]}")
        return ",".join(parts)
    if kind == "flag":
        if value not in ("0", "1"):
            raise ValueError("a flag must be 0 or 1")
        return value
    if kind == "int":
        if not value.isdigit() or int(value) > 10_000_000:
            raise ValueError(f"not a whole number: {value[:20]}")
        return value
    raise ValueError(kind)


def build_command(spider: str, args: dict, limits: dict, run_dir: Path, resume=False) -> list[str]:
    """The scrapy command for a job. Raises ValueError on anything not allowed."""
    if spider not in SPIDERS:
        raise ValueError(f"unknown spider: {spider}")
    rel = run_dir.relative_to(CRAWLER)
    cmd = [sys.executable, "-m", "scrapy", "crawl", spider]
    for k, v in (args or {}).items():
        if v in (None, ""):
            continue
        if k not in SPIDERS[spider]:
            raise ValueError(f"{spider} has no option {k}")
        cmd += ["-a", f"{k}={_check(SPIDERS[spider][k], v)}"]
    if spider != "sitemap_urls":
        cmd += ["-a", f"summary={rel}/{spider}_summary.json"]
        if SERVER_BLOCKED_HOSTS.strip():
            cmd += ["-a", f"exclude_hosts={_check('domains', SERVER_BLOCKED_HOSTS)}"]
    for k, v in (limits or {}).items():
        if k not in LIMITS and k not in ("cache", "skip_known"):
            raise ValueError(f"unknown limit: {k}")
        if v in (None, "", 0, "0"):
            continue
        if k == "cache":
            if str(v) in ("1", "true", "True"):
                cmd += ["-s", "HTTPCACHE_ENABLED=1"]
            continue
        if k == "skip_known":
            if str(v) in ("1", "true", "True"):
                if spider not in ("hust", "site_count"):
                    raise ValueError(f"{spider} can't skip known pages")
                cmd += ["-a", f"state={rel}/{STATE_FILE}"]
            continue
        n = int(_check("int", v))
        cmd += ["-s", f"{LIMITS[k]}={n * 60 if k == 'minutes' else n}"]
    # -O starts the pages file over, -o appends to it when a paused crawl resumes
    cmd += ["-o" if resume else "-O", f"{rel}/pages.jsonl", "-s", f"JOBDIR={rel}/job",
            "-s", f"LOG_FILE={rel}/crawl.log", "-s", "LOG_FILE_APPEND=True"]
    return cmd


# --------------------------------------------------------------------------- state
def _meta_path(rid: str) -> Path:
    if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[a-z0-9_]+", rid or ""):
        raise ValueError("bad run id")
    return RUNS / rid / "run.json"


def read(rid: str) -> dict:
    p = _meta_path(rid)
    if not p.exists():
        raise ValueError("no such run")
    return json.loads(p.read_text(encoding="utf-8"))


def write(meta: dict):
    p = _meta_path(meta["id"])
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def _alive(pid) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def recover():
    """At start-up, a job still marked running whose process is gone was cut off (e.g. by a restart)."""
    if not RUNS.exists():
        return
    for p in RUNS.glob("*/run.json"):
        try:
            m = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if m.get("state") in ("running", "pausing", "stopping") and not _alive(m.get("pid")):
            m.update(state="interrupted", ended=m.get("ended") or now(), pid=None)
            write(m)


def current() -> dict | None:
    with _lock:
        for rid, proc in list(_procs.items()):
            if proc.poll() is None:
                return read(rid)
    return None


def _progress(meta: dict) -> dict:
    """Live counters from the log ("Crawled N pages ... scraped M items") and the files."""
    d = RUNS / meta["id"]
    log = d / "crawl.log"
    out = {"log_bytes": log.stat().st_size if log.exists() else 0}
    if log.exists():
        with open(log, "rb") as f:
            f.seek(max(0, out["log_bytes"] - 20000))
            tail = f.read().decode("utf-8", "replace")
        m = None
        for m in re.finditer(r"Crawled (\d+) pages \(at (\d+) pages/min\), scraped (\d+) items \(at (\d+) items/min\)", tail):
            pass
        if m:
            out.update(crawled=int(m[1]), pages_per_min=int(m[2]), items=int(m[3]), items_per_min=int(m[4]))
        out["errors"] = tail.count("] ERROR:")
        out["throttled_429"] = tail.count(" 429 ")
    pages = d / "pages.jsonl"
    if pages.exists():
        out["pages_bytes"] = pages.stat().st_size
        with open(pages, "rb") as f:
            out["saved"] = sum(1 for _ in f)
    return out


def list_runs() -> list[dict]:
    if not RUNS.exists():
        return []
    out = []
    for p in sorted(RUNS.glob("*/run.json"), reverse=True):
        try:
            m = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            continue
        m["progress"] = _progress(m)
        out.append(m)
    return out


def log_tail(rid: str, offset: int = 0, max_bytes: int = 64000) -> dict:
    log = RUNS / read(rid)["id"] / "crawl.log"
    if not log.exists():
        return {"offset": 0, "text": ""}
    size = log.stat().st_size
    offset = int(offset)
    if offset <= 0 or offset > size:
        offset = max(0, size - max_bytes)
    with open(log, "rb") as f:
        f.seek(offset)
        data = f.read(max_bytes)
    return {"offset": offset + len(data), "size": size, "text": data.decode("utf-8", "replace")}


# --------------------------------------------------------------------------- control
def _launch(meta: dict, cmd: list[str], cwd: Path):
    log = RUNS / meta["id"] / "crawl.log"
    with open(log, "ab") as lf:
        lf.write(f"\n===== {now()} {' '.join(cmd)}\n".encode())
        proc = subprocess.Popen(cmd, cwd=cwd, stdout=lf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                start_new_session=True, env={**os.environ, "PYTHONUNBUFFERED": "1"})
    _procs[meta["id"]] = proc
    meta.update(state="running", pid=proc.pid, ended=None, exit_code=None, command=cmd)
    meta.setdefault("starts", []).append(now())
    write(meta)
    threading.Thread(target=_wait, args=(meta["id"], proc), daemon=True).start()


def _wait(rid: str, proc: subprocess.Popen):
    code = proc.wait()
    with _lock:
        meta = read(rid)
        asked = meta.get("state")
        if asked == "pausing":
            state = "paused"
        elif asked == "stopping":
            state = "killed" if meta.pop("killed", None) else "stopped"
        else:
            state = "finished" if code == 0 else "failed"
        summ = next(iter(sorted((RUNS / rid).glob("*_summary.json"))), None)
        if summ:
            try:
                meta["finished_reason"] = json.loads(summ.read_text(encoding="utf-8")).get("finished_reason")
            except ValueError:
                pass
        meta.update(state=state, exit_code=code, ended=now(), pid=None)
        write(meta)
        _procs.pop(rid, None)


def start(spider: str, args: dict | None = None, limits: dict | None = None, note: str = "") -> dict:
    with _lock:
        busy = [r for r, p in _procs.items() if p.poll() is None]
        if busy:
            raise RuntimeError(f"run {busy[0]} is still going; pause or stop it first")
        rid = datetime.now().strftime("%Y%m%d-%H%M%S-") + (spider if spider in SPIDERS else "x")
        d = RUNS / rid
        cmd = build_command(spider, args or {}, limits or {}, d)  # validates before anything is created
        d.mkdir(parents=True)
        if str((limits or {}).get("skip_known", "")) in ("1", "true", "True"):
            # snapshot every page crawled so far (index, runs, imports) and the links nobody followed yet,
            # then crawl only what is new; a resume reuses the same snapshot
            export = [sys.executable, "scripts/export_crawl_state.py", "--out", str((d / STATE_FILE).relative_to(CRAWLER)),
                      "--links", str(SEARCH_ENGINE / "data" / "links.jsonl.gz")]
            cmd = ["/bin/sh", "-c", f"{shlex.join(export)} && exec {shlex.join(cmd)}"]
        meta = {"id": rid, "kind": "crawl", "spider": spider, "args": args or {}, "limits": limits or {},
                "note": str(note)[:200], "created": now()}
        _launch(meta, cmd, CRAWLER)
        return meta


def resume(rid: str) -> dict:
    with _lock:
        if any(p.poll() is None for p in _procs.values()):
            raise RuntimeError("another run is still going")
        meta = read(rid)
        if meta.get("kind") != "crawl" or meta.get("state") not in ("paused", "interrupted", "stopped", "killed", "failed"):
            raise RuntimeError(f"run is {meta.get('state')}, nothing to resume")
        if not (RUNS / rid / "job").exists():
            raise RuntimeError("this run has no saved queue (job/) to resume from")
        cmd = build_command(meta["spider"], meta["args"], meta["limits"], RUNS / rid, resume=True)
        _launch(meta, cmd, CRAWLER)
        return meta


def signal_run(rid: str, how: str) -> dict:
    """pause: Ctrl+C once (Scrapy finishes in-flight requests and saves its queue);
    stop: same, but the run is marked stopped; kill: end it now."""
    with _lock:
        proc = _procs.get(rid)
        if not proc or proc.poll() is not None:
            raise RuntimeError("that run is not running")
        meta = read(rid)
        if how in ("pause", "stop"):
            meta["state"] = "pausing" if how == "pause" else "stopping"
            write(meta)
            os.killpg(proc.pid, signal.SIGINT)
        elif how == "kill":
            meta.update(state="stopping", killed=True)
            write(meta)
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            raise ValueError(how)
        return meta


def delete(rid: str):
    with _lock:
        meta = read(rid)
        proc = _procs.get(meta["id"])
        if proc and proc.poll() is None:
            raise RuntimeError("stop the run before deleting it")
        if meta.get("promoted"):
            raise RuntimeError("this run feeds the search index; promote another run first")
        shutil.rmtree(RUNS / meta["id"])


# --------------------------------------------------------------------------- search index
INDEX_INPUT = OUTPUT / "hust_pages.jsonl"   # what search-engine/build_index.py reads first


def promote(rid: str) -> dict:
    """Make a finished hust run the input of the search index (the old input is kept as .prev)."""
    with _lock:
        meta = read(rid)
        if meta.get("spider") != "hust":
            raise RuntimeError("only a hust crawl has the page text the index needs")
        if meta.get("state") in ("running", "pausing", "stopping"):
            raise RuntimeError("wait for the run to finish")
        src = RUNS / rid / "pages.jsonl"
        if not src.exists() or src.stat().st_size == 0:
            raise RuntimeError("the run saved no pages")
        if INDEX_INPUT.exists() and not INDEX_INPUT.is_symlink():
            INDEX_INPUT.replace(INDEX_INPUT.with_name("hust_pages.prev.jsonl"))
        tmp = INDEX_INPUT.with_suffix(".tmp")
        shutil.copyfile(src, tmp)
        tmp.replace(INDEX_INPUT)
        for p in RUNS.glob("*/run.json"):
            m = json.loads(p.read_text(encoding="utf-8"))
            if m.pop("promoted", None):
                write(m)
        meta["promoted"] = now()
        write(meta)
        (OUTPUT / "index_input.json").write_text(json.dumps({"source": f"run {rid}", "at": meta["promoted"]}), encoding="utf-8")
        return meta


def merge(datasets: list) -> dict:
    """Merge page datasets into output/merged_pages.jsonl with scripts/merge_pages.py, as a job.
    One record per page (best copy wins); the result can then be made the index input."""
    from data import resolve
    if not isinstance(datasets, list) or len(datasets) < 2:
        raise ValueError("pick at least two datasets to merge")
    paths = [resolve(str(d)) for d in datasets]            # refuses anything outside output/
    if len(set(paths)) != len(paths):
        raise ValueError("a dataset is listed twice")
    out = OUTPUT / "merged_pages.jsonl"
    if out.resolve() in {p.resolve() for p in paths}:
        raise ValueError("merged_pages.jsonl is the output; merge it under another name first")
    with _lock:
        if any(p.poll() is None for p in _procs.values()):
            raise RuntimeError("another run is still going")
        rid = datetime.now().strftime("%Y%m%d-%H%M%S-") + "merge"
        (RUNS / rid).mkdir(parents=True)
        rel = [str(p.relative_to(CRAWLER)) for p in paths]
        meta = {"id": rid, "kind": "merge", "spider": None, "args": {"inputs": rel}, "limits": {}, "created": now(),
                "output": str(out.relative_to(CRAWLER))}
        _launch(meta, [sys.executable, "scripts/merge_pages.py", str(out.relative_to(CRAWLER)), *rel], CRAWLER)
        return meta


def delete_dataset(ds: str) -> dict:
    """Delete a merged or imported pages file (and its summary). Refuses everything else."""
    from data import _cache, deletable, resolve, summary_for
    p = resolve(ds)
    if not deletable(p):
        raise RuntimeError("only merged_pages and files in output/imports/ can be deleted here")
    with _lock:
        if any(proc.poll() is None for proc in _procs.values()):
            raise RuntimeError("a job is running; delete when it has finished")
        summ = summary_for(p)
        p.unlink()
        if summ is not None and summ.exists():
            summ.unlink()
        _cache.pop(ds, None)
    return {"ok": True, "deleted": ds}


def promote_dataset(ds: str) -> dict:
    """Make any pages dataset (e.g. output/merged_pages.jsonl) the index input; the old input is kept as .prev."""
    from data import resolve
    src = resolve(ds)
    if src.name.startswith(("sitemap_urls", "site_count_pages")):
        raise RuntimeError("only hust pages (with page text) can feed the index")
    if src.resolve() == INDEX_INPUT.resolve():
        raise RuntimeError("that is already the index input")
    with _lock:
        if INDEX_INPUT.exists() and not INDEX_INPUT.is_symlink():
            INDEX_INPUT.replace(INDEX_INPUT.with_name("hust_pages.prev.jsonl"))
        tmp = INDEX_INPUT.with_suffix(".tmp")
        if src.suffix == ".gz":
            import gzip
            with gzip.open(src, "rb") as fi, open(tmp, "wb") as fo:
                shutil.copyfileobj(fi, fo)
        else:
            shutil.copyfile(src, tmp)
        tmp.replace(INDEX_INPUT)
        for p in RUNS.glob("*/run.json"):
            m = json.loads(p.read_text(encoding="utf-8"))
            if m.pop("promoted", None):
                write(m)
        info = {"source": ds, "at": now()}
        (OUTPUT / "index_input.json").write_text(json.dumps(info), encoding="utf-8")
        return info


def index_input() -> dict | None:
    p = OUTPUT / "index_input.json"
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    except ValueError:
        return None


# --------------------------------------------------------------------------- shared crawl state
_state_lock = threading.Lock()


def crawl_state(max_age: int = 300) -> Path:
    """output/crawl_state.txt.gz for laptops (see ircrawler/crawlstate.py), rebuilt when older than max_age s."""
    sys.path.insert(0, str(CRAWLER / "scripts"))
    import export_crawl_state
    dest = OUTPUT / "crawl_state.txt.gz"
    with _state_lock:
        if not dest.exists() or time.time() - dest.stat().st_mtime > max_age:
            export_crawl_state.export(OUTPUT, dest, SEARCH_ENGINE / "data" / "links.jsonl.gz")
    return dest


IMPORT_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
MAX_IMPORT = 2 * 1024 ** 3


def save_import(name: str, stream, length: int) -> dict:
    """Store an uploaded pages file as output/imports/<name>_pages.jsonl[.gz] (gzip detected by its bytes)."""
    name = (name or "").strip().lower().removesuffix(".gz").removesuffix(".jsonl").removesuffix("_pages")
    if not IMPORT_NAME.match(name):
        raise ValueError("name: lowercase letters, digits, - and _ (e.g. ruven_ts)")
    if not 0 < length <= MAX_IMPORT:
        raise ValueError("empty file or larger than 2 GB")
    d = OUTPUT / "imports"
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f".upload-{name}"
    left = length
    with open(tmp, "wb") as f:
        while left:
            chunk = stream.read(min(1 << 20, left))
            if not chunk:
                break
            f.write(chunk)
            left -= len(chunk)
    if left:
        tmp.unlink(missing_ok=True)
        raise ValueError("upload cut off")
    with open(tmp, "rb") as f:
        gz = f.read(2) == b"\x1f\x8b"
    dest = d / f"{name}_pages.jsonl{'.gz' if gz else ''}"
    import gzip
    try:
        with (gzip.open(tmp, "rt", encoding="utf-8") if gz else open(tmp, encoding="utf-8")) as f:
            first = json.loads(f.readline())
        if not isinstance(first, dict) or not str(first.get("url", "")).startswith("http"):
            raise ValueError
    except (ValueError, OSError, UnicodeDecodeError):
        tmp.unlink(missing_ok=True)
        raise ValueError("not a pages file: the first line must be a JSON record with a url") from None
    tmp.replace(dest)
    return {"saved": str(dest.relative_to(CRAWLER)), "bytes": length}


def _search_python() -> Path:
    py = SEARCH_ENGINE / ".venv-docker" / "bin" / "python"
    return py if py.exists() else Path(sys.executable)


def add_to_index(datasets: list) -> dict:
    """Merge new page datasets into the main index file (output/hust_pages.jsonl) and rebuild the
    search index, as one job (scripts/update_index.py). Pages already in the index stay."""
    from data import resolve
    if isinstance(datasets, str):
        datasets = [datasets]
    if not isinstance(datasets, list) or not datasets:
        raise ValueError("pick a dataset to add")
    paths = [resolve(str(d)) for d in datasets]            # refuses anything outside output/
    if len(set(paths)) != len(paths):
        raise ValueError("a dataset is listed twice")
    for p in paths:
        if p.resolve() in (INDEX_INPUT.resolve(), INDEX_INPUT.with_name("hust_pages.prev.jsonl").resolve()):
            raise ValueError("that is the main index file itself")
        if p.name.startswith(("sitemap_urls", "site_count_pages")):
            raise ValueError("only hust pages (with page text) can feed the index")
        if p.parent.parent == RUNS:
            meta = read(p.parent.name)
            if meta.get("spider") != "hust":
                raise ValueError("only a hust crawl has the page text the index needs")
            if meta.get("state") in ("running", "pausing", "stopping"):
                raise RuntimeError("wait for the run to pause or finish")
    with _lock:
        if any(p.poll() is None for p in _procs.values()):
            raise RuntimeError("another run is still going")
        rid = datetime.now().strftime("%Y%m%d-%H%M%S-") + "addindex"
        (RUNS / rid).mkdir(parents=True)
        rel = [str(p.relative_to(CRAWLER)) for p in paths]
        meta = {"id": rid, "kind": "add_index", "spider": None, "args": {"inputs": rel}, "limits": {}, "created": now(),
                "output": str(INDEX_INPUT.relative_to(CRAWLER))}
        cmd = [sys.executable, "scripts/update_index.py", *rel, "--search-engine", str(SEARCH_ENGINE),
               "--python", str(_search_python())]
        if not (SEARCH_ENGINE / "build_index.py").exists():
            cmd.append("--no-reindex")
        _launch(meta, cmd, CRAWLER)
        return meta


def reindex() -> dict:
    """Rebuild the Elasticsearch index with search-engine/build_index.py, as a job with its own log."""
    py = _search_python()
    if not (SEARCH_ENGINE / "build_index.py").exists():
        raise RuntimeError(f"no search engine at {SEARCH_ENGINE}")
    with _lock:
        if any(p.poll() is None for p in _procs.values()):
            raise RuntimeError("another run is still going")
        rid = datetime.now().strftime("%Y%m%d-%H%M%S-") + "reindex"
        (RUNS / rid).mkdir(parents=True)
        meta = {"id": rid, "kind": "reindex", "spider": None, "args": {}, "limits": {}, "created": now(),
                "input": str(INDEX_INPUT.relative_to(CRAWLER)) if INDEX_INPUT.exists() else "output/hust_pages.jsonl.gz"}
        _launch(meta, [str(py), "build_index.py"], SEARCH_ENGINE)
        return meta


def discover() -> dict:
    """Find *.hust.edu.vn hosts with scripts/discover_subdomains.py, as a job with its own log.
    Writes output/subdomains.json and output/subdomain_seeds.txt, which the next hust crawl starts from."""
    with _lock:
        if any(p.poll() is None for p in _procs.values()):
            raise RuntimeError("another run is still going")
        rid = datetime.now().strftime("%Y%m%d-%H%M%S-") + "discover"
        (RUNS / rid).mkdir(parents=True)
        meta = {"id": rid, "kind": "discover", "spider": None, "args": {}, "limits": {}, "created": now()}
        _launch(meta, [sys.executable, "scripts/discover_subdomains.py"], CRAWLER)
        return meta
