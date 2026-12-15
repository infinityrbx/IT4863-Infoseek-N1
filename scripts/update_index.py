"""Add new crawl outputs to the main index file, then rebuild the search index.

    python scripts/update_index.py NEW [NEW ...] [--search-engine DIR] [--python PY] [--no-reindex]

The main index file is output/hust_pages.jsonl: the one file search-engine/build_index.py reads.
Instead of replacing it with each new crawl, new crawls (a dashboard run, a file imported from a
laptop, ...) are merged into it:

1. output/hust_pages.jsonl is moved to output/hust_pages.prev.jsonl (the backup; the one before is dropped).
2. prev + NEW are merged with scripts/merge_pages.py into a new output/hust_pages.jsonl:
   one record per page, the best copy wins (HTTP 200, then more text, then newest),
   every page keeps a "source" naming the crawl it came from, and URLs the current skip rules
   reject are dropped. Pages only in the old index stay, so nothing is lost when a new crawl is partial.
3. output/index_input.json records what went in; output/index_merge_summary.json has the counts.
4. build_index.py rebuilds Elasticsearch from the new file (search answers from the old index until then).

If the merge fails, the old file is put back.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))

from merge_pages import merge, source_label  # noqa: E402

OUTPUT = ROOT / "output"
MAIN = OUTPUT / "hust_pages.jsonl"
PREV = OUTPUT / "hust_pages.prev.jsonl"


def update(new: list[Path], output: Path = OUTPUT) -> dict:
    main, prev = output / MAIN.name, output / PREV.name
    new = [p.resolve() for p in new]
    if main.resolve() in new or prev.resolve() in new:
        raise ValueError("the main index file can't be added to itself")
    inputs, labels = [], {}
    if main.exists():
        main.replace(prev)
        inputs.append(prev)
        labels[prev] = "main index"     # only for old records that have no source yet
    inputs += new
    try:
        summary = merge(inputs, main, labels=labels, summary_path=output / "index_merge_summary.json")
    except BaseException:
        if prev.exists() and not main.exists():
            prev.replace(main)
        raise
    info = {"source": "main index + " + ", ".join(source_label(p) for p in new),
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "pages": summary["pages"],
            "added": [str(p.relative_to(ROOT)) if ROOT in p.parents else str(p) for p in new]}
    (output / "index_input.json").write_text(json.dumps(info), encoding="utf-8")
    return summary


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("new", type=Path, nargs="+", help="pages files to add (.jsonl or .jsonl.gz)")
    ap.add_argument("--search-engine", type=Path, default=ROOT.parent / "search-engine")
    ap.add_argument("--python", default=sys.executable, help="python of the search engine")
    ap.add_argument("--no-reindex", action="store_true", help="only update the file")
    a = ap.parse_args()
    missing = [str(p) for p in a.new if not p.is_file()]
    if missing:
        ap.error("no such file: " + ", ".join(missing))
    s = update(a.new)
    for i in s["inputs"]:
        print(f"{i['input']} ({i['source']}): read {i['read']}, kept {i['kept']}, new {i['new']}, "
              f"replaced {i['replaced']}, duplicates {i['duplicates']}, dropped by skip rules {i['dropped_by_rules']}")
    print(f"main index file now has {s['pages']} pages: {MAIN.relative_to(ROOT)} (backup: {PREV.relative_to(ROOT)})", flush=True)
    if a.no_reindex:
        return
    print("rebuilding the search index ...", flush=True)
    sys.exit(subprocess.call([a.python, "build_index.py"], cwd=a.search_engine))


if __name__ == "__main__":
    main()
