"""Find hust.edu.vn subdomains instead of relying on a hand-written seed list.

    python scripts/discover_subdomains.py                                  # from the crawler folder
    python scripts/discover_subdomains.py --lists ../hust.edu.vn-2026/*.txt # also read other groups' URL lists
    python scripts/discover_subdomains.py --no-dns-guess --no-ct           # offline sources only

Sources (each host records which ones found it):
  ct        certificate transparency logs (crt.sh, then certspotter as a fallback): every
            HTTPS certificate ever issued for *.hust.edu.vn names its hosts
  links     hosts that crawled pages link to (search-engine/data/links.jsonl.gz, output/*.jsonl)
  crawl     hosts already in output/*_summary.json
  lists     hostnames in any text files given with --lists
  dns       common names (www, tuyensinh, lib, ...) that resolve in DNS

Then every host is probed once: DNS lookup, then GET https://host/ (http:// if that fails),
following redirects. One request per host, 8 hosts at a time.

Output:
  output/subdomains.json        every candidate: sources, status, final URL, title, verdict
  output/subdomain_seeds.txt    live content hosts, one per line; the hust spider starts from these

Verdicts: live, infra (answers, but a CA, hosting panel, API, test copy, office or LMS app),
login (portal/login page), redirect (goes to another host), error (HTTP 4xx/5xx),
unreachable (DNS ok, no HTTP answer), no_dns, excluded (filters.EXCLUDED_HOSTS, not probed).
Standard library only.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import glob
import gzip
import html
import json
import os
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ircrawler.filters import EXCLUDED_HOSTS  # noqa: E402
from ircrawler.settings import USER_AGENT  # noqa: E402

# The spider doesn't check certificates (Scrapy's default), so the probe mustn't either: several
# content hosts (congdoan, sie, tuyendung, tccb, ithub) have broken chains and would be marked unreachable.
NO_VERIFY = ssl._create_unverified_context()

DOMAIN = "hust.edu.vn"
HOST_RE = re.compile(r"\b((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+hust\.edu\.vn)\b", re.I)
VALID_HOST = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*hust\.edu\.vn$")
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
# Hosts that answer but are infrastructure, not pages to index: certificate authorities, hosting
# panels, APIs, test/dev copies, file stores, office apps. Shown as "infra", never used as seeds.
INFRA_RE = re.compile(r"^(?:crl|ocsp|ca|pki|[a-z-]*-ca|intermediate-ca|root-ca|hosting[a-z0-9-]*|cpanel|webmail|"
                      r"mail|smtp|vpn|proxy|dns|ns\d*|api|[a-z0-9-]*-api|[a-z0-9-]*api|baotri|test|testing|dev|"
                      r"[a-z0-9-]*-dev|staging|demo|drive|storage|files?|file-server|backup|doffice|bkoffice|"
                      r"office|bksign|sso|totp|credentials-manager|pdf-[a-z-]+|signature-[a-z-]+|lms(?:-[a-z0-9]+)?)$")
LOGIN_RE = re.compile(r'type=["\']?password|đăng nhập|dang-nhap|/login|sign in', re.I)

# Common subdomain names on Vietnamese university sites, for the DNS guess source.
GUESSES = """www en vi ts tuyensinh tuyen-sinh tuyensinhdaihoc tsa ts-hn sdh saudaihoc daotao dtdh ctsv svbk
sinhvien csv alumni cuusinhvien congdoan doanthanhnien dtn hsv ktx tuyendung jobs vieclam bulletin news tintuc
library lib thuvien dlib jst journal tapchi research khcn nckh htqt oia international event events dtlt clc
bktech bk-fund xttn soict sme scls smse sem seee fami sofl fed fpt gdqp gdtc sep set sie mse see bme iet fintech
act ai4life aist bkcs icea navis vjiist inapro bmec srn qmfs sami chemeng cla hpcc iep ineep ste ttmt nxbbk
map is ihere sheer ebsea bknic bkcontech ctt hpc ai ds data cs it elearning moodle lms exam thi khaothi qa
kdcl dbcl ptn lab labs innovation startup bkhn bk vien khoa truong school tv media press english japanese
""".split()


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def clean(host: str) -> str | None:
    h = host.strip().lower().rstrip(".")
    h = h[2:] if h.startswith("*.") else h
    h = h[4:] if h.startswith("www.") else h
    return h if VALID_HOST.match(h) else None


def is_infra(host: str) -> bool:
    """True if any label left of hust.edu.vn names infrastructure (crl-root-ca, lms.fintech, ...)."""
    labels = host[: -len(DOMAIN)].rstrip(".").split(".") if host != DOMAIN else []
    return any(INFRA_RE.match(lb) for lb in labels)


def is_excluded(host: str) -> bool:
    # a host under an excluded host (e.g. 0-ieeexplore-ieee-org.libopac.hust.edu.vn) is excluded too
    return any(host == e or host.endswith("." + e) for e in EXCLUDED_HOSTS)


def fetch(url: str, timeout: int = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


# --------------------------------------------------------------------------- sources
def from_ct() -> set[str]:
    hosts = set()
    try:
        rows = json.loads(fetch(f"https://crt.sh/?q=%25.{DOMAIN}&output=json", timeout=90))
        for r in rows:
            for name in str(r.get("name_value", "")).split():
                if (h := clean(name)):
                    hosts.add(h)
        return hosts
    except Exception as e:  # crt.sh is often slow or down
        print(f"  crt.sh failed ({e}); trying certspotter", flush=True)
    try:
        url = f"https://api.certspotter.com/v1/issuances?domain={DOMAIN}&include_subdomains=true&expand=dns_names"
        while url:
            rows = json.loads(fetch(url))
            for r in rows:
                for name in r.get("dns_names", []):
                    if (h := clean(name)):
                        hosts.add(h)
            # free API pages with ?after=<last id>; stop after 20 pages to stay polite
            url = (f"https://api.certspotter.com/v1/issuances?domain={DOMAIN}&include_subdomains=true"
                   f"&expand=dns_names&after={rows[-1]['id']}") if len(rows) >= 100 and len(hosts) < 5000 else None
            time.sleep(1)
    except Exception as e:
        print(f"  certspotter failed too ({e}); continuing without certificate logs", flush=True)
    return hosts


def from_text_files(paths) -> set[str]:
    hosts = set()
    for p in paths:
        opener = gzip.open if str(p).endswith(".gz") else open
        try:
            with opener(p, "rt", encoding="utf-8", errors="replace") as f:
                for line in f:
                    for m in HOST_RE.findall(line):
                        if (h := clean(m)):
                            hosts.add(h)
        except OSError as e:
            print(f"  can't read {p}: {e}")
    return hosts


def from_links() -> set[str]:
    files = [ROOT / "search-engine" / "data" / "links.jsonl.gz",
             *[Path(p) for p in glob.glob(str(ROOT / "output" / "*.jsonl"))],
             *[Path(p) for p in glob.glob(str(ROOT / "output" / "runs" / "*" / "pages.jsonl"))]]
    return from_text_files([f for f in files if f.exists()])


def from_crawl() -> set[str]:
    hosts = set()
    for p in glob.glob(str(ROOT / "output" / "*_summary.json")) + glob.glob(str(ROOT / "output" / "runs" / "*" / "*_summary.json")):
        try:
            s = json.load(open(p, encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for key in ("content_pages_by_host", "pages_by_host"):
            for h in (s.get(key) or {}):
                if (c := clean(h)):
                    hosts.add(c)
    return hosts


def resolves(host: str) -> bool:
    try:
        socket.getaddrinfo(host, 443)
        return True
    except (socket.gaierror, UnicodeError, OSError):
        return False


def from_dns_guess(workers: int) -> set[str]:
    names = {f"{g}.{DOMAIN}" for g in GUESSES}
    with cf.ThreadPoolExecutor(workers * 4) as ex:
        return {h for h, ok in zip(names, ex.map(resolves, names)) if ok}


# --------------------------------------------------------------------------- probe
def probe(host: str, timeout: int) -> dict:
    rec = {"host": host, "checked_at": now()}
    if is_excluded(host):
        return {**rec, "verdict": "excluded"}
    if not resolves(host):
        return {**rec, "verdict": "no_dns"}
    last_err = None
    for scheme in ("https", "http"):
        url = f"{scheme}://{host}/"
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,*/*"})
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=NO_VERIFY) as r:
                status, final, ctype = r.status, r.geturl(), r.headers.get("Content-Type", "")
                body = r.read(200_000).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            status, final, ctype, body = e.code, e.geturl() or url, e.headers.get("Content-Type", ""), ""
        except Exception as e:  # TLS errors, timeouts, refused connections
            last_err = f"{type(e).__name__}: {e}"[:200]
            continue
        title = html.unescape(" ".join((TITLE_RE.search(body).group(1) if TITLE_RE.search(body) else "").split()))[:160]
        final_host = clean(urllib.parse.urlsplit(final).hostname or "") or (urllib.parse.urlsplit(final).hostname or "")
        rec.update(url=url, status=status, final_url=final, final_host=final_host, title=title,
                   content_type=ctype.split(";")[0], bytes=len(body))
        if is_infra(host):
            rec["verdict"] = "infra"
        elif final_host != host:
            rec["verdict"] = "redirect"
        elif status >= 400:
            rec["verdict"] = "error"
        elif LOGIN_RE.search(body) and len(re.sub(r"<[^>]+>", " ", body).split()) < 400:
            rec["verdict"] = "login"   # short page that is mostly a login form
        elif "html" not in ctype.lower():
            rec["verdict"] = "error"
        else:
            rec["verdict"] = "live"
        return rec
    return {**rec, "verdict": "unreachable", "error": last_err}


# --------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lists", nargs="*", default=[], help="text files with URLs or hostnames (other groups' lists)")
    ap.add_argument("--no-ct", action="store_true", help="skip certificate transparency logs")
    ap.add_argument("--no-dns-guess", action="store_true", help="skip guessing common names")
    ap.add_argument("--workers", type=int, default=8, help="hosts probed at the same time")
    ap.add_argument("--timeout", type=int, default=15)
    ap.add_argument("--out", default=str(ROOT / "output"))
    a = ap.parse_args()

    found: dict[str, set[str]] = {}

    def add(source, hosts):
        for h in hosts:
            found.setdefault(h, set()).add(source)
        print(f"  {source:<6} {len(hosts):4d} hosts", flush=True)

    print("1. collecting candidates")
    add("crawl", from_crawl())
    add("links", from_links())
    if a.lists:
        add("lists", from_text_files([p for pat in a.lists for p in glob.glob(pat)]))
    if not a.no_ct:
        add("ct", from_ct())
    if not a.no_dns_guess:
        add("dns", from_dns_guess(a.workers))
    found.setdefault(DOMAIN, set()).add("root")
    print(f"   {len(found)} unique hosts")

    print(f"2. probing each host ({a.workers} at a time, one request each)", flush=True)
    results = []
    with cf.ThreadPoolExecutor(a.workers) as ex:
        futs = {ex.submit(probe, h, a.timeout): h for h in sorted(found)}
        for i, fut in enumerate(cf.as_completed(futs), 1):
            r = fut.result()
            r["sources"] = sorted(found[r["host"]])
            results.append(r)
            if i % 25 == 0:
                print(f"   {i}/{len(found)}", flush=True)
    results.sort(key=lambda r: (r["verdict"] != "live", r["host"]))

    live = {r["host"] for r in results if r["verdict"] == "live"}
    seeds = sorted(live)
    os.makedirs(a.out, exist_ok=True)
    out_json = os.path.join(a.out, "subdomains.json")
    out_txt = os.path.join(a.out, "subdomain_seeds.txt")
    counts = {}
    for r in results:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    json.dump({"generated_at": now(), "domain": DOMAIN, "counts": counts, "hosts": results},
              open(out_json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    with open(out_txt, "w", encoding="utf-8") as f:
        f.write(f"# live *.{DOMAIN} hosts found by scripts/discover_subdomains.py on {now()}\n")
        f.write("# the hust spider starts from each of these; edit freely, '#' lines are ignored\n")
        f.writelines(h + "\n" for h in seeds)
    by_source = {}
    for r in results:
        if r["verdict"] == "live":
            for s in r["sources"]:
                by_source[s] = by_source.get(s, 0) + 1
    print("3. results: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1])))
    print("   live hosts per source: " + ", ".join(f"{k} {v}" for k, v in sorted(by_source.items())))
    only_new = [r["host"] for r in results if r["verdict"] == "live" and r["sources"] in (["ct"], ["dns"], ["ct", "dns"])]
    if only_new:
        print(f"   live hosts no crawl, link or list had found ({len(only_new)}): {', '.join(only_new)}")
    print(f"   wrote {out_json} and {out_txt} ({len(seeds)} seeds)")


if __name__ == "__main__":
    main()
