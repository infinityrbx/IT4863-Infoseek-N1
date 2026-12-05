"""Write the shared crawl state (ircrawler/crawlstate.py) from everything crawled so far.

    python scripts/export_crawl_state.py                       # -> output/crawl_state.txt.gz
    python scripts/export_crawl_state.py --out /tmp/state.txt.gz

known     every page in the index input, the dashboard runs, merged files and imports
          (output/hust_pages.jsonl[.gz], output/merged_pages.jsonl, output/runs/*/pages.jsonl,
          output/imports/*_pages.jsonl[.gz]), by page_key and canonical URL
frontier  links on those pages (their "links" field, and search-engine/data/links.jsonl.gz for
          older crawls) to *.hust.edu.vn pages that are not known, not excluded and not skipped
seed      live hosts from output/subdomain_seeds.txt

Then on a laptop:
    python -m scrapy crawl hust -a state=crawl_state.txt.gz -a shard=1/3 -s JOBDIR=crawls/mine
"""
from __future__ import annotations

import argparse
import glob
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ircrawler.crawlstate import open_text, write_state  # noqa: E402
from ircrawler.filters import EXCLUDED_HOSTS, skip_reason_for_url  # noqa: E402
from ircrawler.urlnorm import host_of, in_domain, page_key  # noqa: E402

DOMAIN = "hust.edu.vn"


def page_files(out: Path) -> list[Path]:
    pats = ["hust_pages.jsonl", "hust_pages.jsonl.gz", "merged_pages.jsonl", "runs/*/pages.jsonl",
            "imports/*_pages.jsonl", "imports/*_pages.jsonl.gz"]
    files = []
    for pat in pats:
        files += [Path(p) for p in sorted(glob.glob(str(out / pat)))]
    return [f for f in files if f.is_file()]


def _excluded(host: str) -> bool:
    return any(host == e or host.endswith("." + e) for e in EXCLUDED_HOSTS)


def build(out_dir: Path, link_graph: Path | None) -> tuple[set, set, list, dict]:
    known, links = set(), set()
    stats = {"files": {}}
    for f in page_files(out_dir):
        n = 0
        with open_text(f) as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if not rec.get("url"):
                    continue
                n += 1
                known.add(page_key(rec["url"]))
                if rec.get("canonical"):
                    known.add(page_key(rec["canonical"]))
                links.update(u for u in rec.get("links") or [] if isinstance(u, str))
        stats["files"][str(f.relative_to(out_dir.parent))] = n
    if link_graph and link_graph.is_file():
        with open_text(link_graph) as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                links.update(l[0] if isinstance(l, list) else l for l in rec.get("links") or [])
    frontier = set()
    for u in links:
        if not isinstance(u, str) or not u.startswith("http"):
            continue
        if not in_domain(u, [DOMAIN], include_subdomains=True) or _excluded(host_of(u)):
            continue
        if skip_reason_for_url(u, skip_tag_archives=True):
            continue
        if page_key(u) not in known:
            frontier.add(u)
    seeds = []
    sf = out_dir / "subdomain_seeds.txt"
    if sf.exists():
        seeds = [ln.split("#", 1)[0].strip() for ln in sf.read_text(encoding="utf-8").splitlines()]
        seeds = [h for h in seeds if h]
    stats.update(known=len(known), links_seen=len(links), frontier=len(frontier), seeds=len(seeds))
    return known, frontier, seeds, stats


def export(out_dir: Path, dest: Path, link_graph: Path | None) -> dict:
    known, frontier, seeds, stats = build(out_dir, link_graph)
    header = (f"Infoseek crawl state: {stats['known']} known pages, {stats['frontier']} frontier links, "
              f"{stats['seeds']} hosts\nUse: python -m scrapy crawl hust -a state=<this file> [-a shard=1/3]")
    write_state(dest, known, frontier, seeds, header=header)
    return stats


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=ROOT / "output" / "crawl_state.txt.gz")
    ap.add_argument("--links", type=Path, default=ROOT / "search-engine" / "data" / "links.jsonl.gz",
                    help="link graph of older crawls (no 'links' field in their pages)")
    a = ap.parse_args()
    s = export(ROOT / "output", a.out, a.links)
    print(json.dumps(s, indent=1))
    print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
