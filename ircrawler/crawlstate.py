"""Shared crawl state, so several people can crawl at once without fetching pages twice.

The server exports one gzipped text file (scripts/export_crawl_state.py, or the dashboard's
"Download crawl state"), with one tab-separated record per line:

    known<TAB><page_key>       a page already crawled (in the index or a server crawl)
    frontier<TAB><url>         a link found on a crawled page that nobody has crawled yet
    seed<TAB><host>            a live host from the server's subdomain discovery

A local crawl started with  -a state=crawl_state.txt.gz  never requests a known page, starts
from the server's hosts and the frontier, so it picks up where everyone else stopped. With -a shard=2/3 it only
takes hosts whose number (crc32 of the host name) falls in share 2 of 3, so three people can
split the hosts between them.
"""
from __future__ import annotations

import gzip
import zlib
from pathlib import Path


def open_text(path, mode="rt"):
    p = Path(path)
    return gzip.open(p, mode, encoding="utf-8") if p.suffix == ".gz" else open(p, mode, encoding="utf-8")


def load_state(path) -> tuple[set[str], list[str], list[str]]:
    """(known page keys, frontier URLs, seed hosts)"""
    known, frontier, seeds = set(), [], []
    with open_text(path) as f:
        for line in f:
            kind, _, value = line.rstrip("\n").partition("\t")
            value = value.strip()
            if not value:
                continue
            if kind == "known":
                known.add(value)
            elif kind == "frontier":
                frontier.append(value)
            elif kind == "seed":
                seeds.append(value)
    return known, frontier, seeds


def write_state(path, known, frontier, seeds=(), header: str = "") -> None:
    tmp = Path(path).with_name(".tmp-" + Path(path).name)   # keeps the .gz suffix
    with open_text(tmp, "wt") as f:
        if header:
            f.writelines(f"# {ln}\n" for ln in header.splitlines())
        f.writelines(f"seed\t{h}\n" for h in sorted(seeds))
        f.writelines(f"known\t{k}\n" for k in sorted(known))
        f.writelines(f"frontier\t{u}\n" for u in sorted(frontier))
    tmp.replace(path)


def parse_shard(spec: str) -> tuple[int, int] | None:
    """'2/3' -> (1, 3) (zero-based share, number of shares); '' -> None."""
    if not spec:
        return None
    try:
        i, n = (int(x) for x in str(spec).split("/"))
    except ValueError:
        raise ValueError(f"shard must look like 1/3, got {spec!r}") from None
    if not 1 <= i <= n:
        raise ValueError(f"shard {spec!r}: the first number must be between 1 and {n}")
    return i - 1, n


def in_shard(host: str, shard: tuple[int, int] | None) -> bool:
    return shard is None or zlib.crc32(host.encode()) % shard[1] == shard[0]
