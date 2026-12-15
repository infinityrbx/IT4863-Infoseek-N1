"""Merge several crawl outputs into one pages file, one record per page.

    python scripts/merge_pages.py OUT IN [IN ...]
    python scripts/merge_pages.py output/merged_pages.jsonl \
        output/runs/20261205-101750-hust/pages.jsonl output/imports/mac_pages.jsonl

Use it when parts of the site were crawled from different machines, e.g. hosts that block the
server (ts.hust.edu.vn blocks the server's IP) crawled from a laptop and copied to output/imports/.

* Inputs are JSON lines, plain or .gz, as written by the hust spider.
* Two records are the same page when their URLs have the same ircrawler.urlnorm.page_key
  (scheme, www., trailing slash, tracking parameters and fragments ignored).
* Of the copies, the best one is kept: an HTTP 200 over anything else, then more text,
  then the most recent fetch. Ties keep the first input given.
* Broken lines (a crawl still writing) are skipped and counted.
* Every kept record gets a "source" field naming the input it came from ("run 20261205-101750-hust",
  "import ts_mac", ...), so the index can tell where each page came from. A record that already has
  a source (from an earlier merge) keeps it.
* Pages whose URL the crawler's current skip rules reject (ircrawler/filters.py: work calendars,
  filter combinations, ...) are dropped, so a crawl made with older rules is cleaned on the way.
  --keep-all turns that off.
* OUT is written to a temporary file and renamed at the end, so a reader never sees half a file.
  Next to it, <stem>_summary.json holds pages per host and per input, for the dashboard.
"""
from __future__ import annotations

import argparse
import gzip
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ircrawler.filters import skip_reason_for_url  # noqa: E402
from ircrawler.urlnorm import host_of, page_key  # noqa: E402


def source_label(path: Path) -> str:
    """output/runs/<id>/pages.jsonl -> 'run <id>'; output/imports/ts_mac_pages.jsonl -> 'import ts_mac'."""
    parts = path.parts
    if "runs" in parts and parts.index("runs") + 1 < len(parts) - 1:
        return "run " + parts[parts.index("runs") + 1]
    name = path.name.removesuffix(".gz").removesuffix(".jsonl").removesuffix("_pages")
    return ("import " if "imports" in parts else "") + name


def _open(path: Path):
    return gzip.open(path, "rt", encoding="utf-8") if path.suffix == ".gz" else open(path, encoding="utf-8")


def _rank(rec: dict, order: int):
    text_chars = rec.get("text_chars")
    if text_chars is None:
        text_chars = len(rec.get("text") or "")
    return (rec.get("status") == 200, text_chars, rec.get("fetched_at") or "", -order)


def merge(inputs: list[Path], out: Path, apply_rules: bool = True, labels: dict | None = None,
          summary_path: Path | None = None) -> dict:
    """labels: input path -> source label, instead of source_label(path).
    summary_path: where to write the summary, instead of <stem>_summary.json next to OUT."""
    best: dict[str, tuple] = {}        # key -> (rank, input index, record)
    stats = []
    for n, path in enumerate(inputs):
        label = (labels or {}).get(path) or source_label(path)
        s = {"input": str(path), "source": label, "read": 0, "bad_lines": 0, "no_url": 0, "dropped_by_rules": 0,
             "new": 0, "replaced": 0, "duplicates": 0}
        with _open(path) as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    s["bad_lines"] += 1
                    continue
                s["read"] += 1
                url = rec.get("url")
                if not url:
                    s["no_url"] += 1
                    continue
                if apply_rules and skip_reason_for_url(url, skip_tag_archives=True):
                    s["dropped_by_rules"] += 1
                    continue
                rec.setdefault("source", label)
                key = page_key(url)
                rank = _rank(rec, n)
                old = best.get(key)
                if old is None:
                    s["new"] += 1
                    best[key] = (rank, n, rec)
                elif rank > old[0]:
                    s["replaced"] += 1
                    best[key] = (rank, n, rec)
                else:
                    s["duplicates"] += 1
        stats.append(s)

    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    by_host, by_input, by_source = Counter(), Counter(), Counter()
    opener = gzip.open if out.suffix == ".gz" else open
    with opener(tmp, "wt", encoding="utf-8") as f:
        for _, n, rec in best.values():
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            by_host[rec.get("host") or host_of(rec["url"])] += 1
            by_input[str(inputs[n])] += 1
            by_source[rec["source"]] += 1
    tmp.replace(out)

    for s in stats:
        s["kept"] = by_input.get(s["input"], 0)
    summary = {"spider": "merge", "finished_reason": "merged",
               "merged_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "output": str(out), "pages": len(best), "inputs": stats,
               "content_pages_by_source": dict(by_source.most_common()),
               "content_pages_by_host": dict(by_host.most_common())}
    stem = out.name.split(".")[0].removesuffix("_pages")
    (summary_path or out.parent / f"{stem}_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return summary


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=Path, help="pages file to write, e.g. output/merged_pages.jsonl")
    ap.add_argument("inputs", type=Path, nargs="+", help="pages files to merge (.jsonl or .jsonl.gz)")
    ap.add_argument("--keep-all", action="store_true", help="keep pages the current skip rules reject")
    a = ap.parse_args()
    missing = [str(p) for p in a.inputs if not p.is_file()]
    if missing:
        ap.error("no such file: " + ", ".join(missing))
    if a.out.resolve() in {p.resolve() for p in a.inputs}:
        ap.error("the output must not be one of the inputs")
    s = merge(a.inputs, a.out, apply_rules=not a.keep_all)
    for i in s["inputs"]:
        print(f"{i['input']} ({i['source']}): read {i['read']}, kept {i['kept']}, new {i['new']}, "
              f"replaced {i['replaced']}, duplicates {i['duplicates']}, dropped by skip rules {i['dropped_by_rules']}, "
              f"bad lines {i['bad_lines']}")
    print(f"wrote {s['pages']} pages from {len(s['content_pages_by_host'])} hosts to {s['output']}", flush=True)


if __name__ == "__main__":
    main()
