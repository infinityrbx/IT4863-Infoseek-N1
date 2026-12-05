"""Subdomain discovery and the hust spider's start URLs. Offline: no DNS or HTTP."""
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import discover_subdomains as d  # noqa: E402
from ircrawler.spiders import hust
from ircrawler.spiders.hust import default_start_urls, read_seeds_file  # noqa: E402


def test_clean_hostnames():
    assert d.clean("*.SOICT.hust.edu.vn") == "soict.hust.edu.vn"
    assert d.clean("www.hust.edu.vn.") == "hust.edu.vn"
    assert d.clean(" sdh.hust.edu.vn") == "sdh.hust.edu.vn"
    for bad in ("hust.edu.vn.evil.com", "a_b.hust.edu.vn", "-x.hust.edu.vn", "example.com"):
        assert d.clean(bad) is None


def test_excluded_includes_children():
    assert d.is_excluded("ctt.hust.edu.vn")
    assert d.is_excluded("0-ieeexplore-ieee-org.libopac.hust.edu.vn")
    assert not d.is_excluded("soict.hust.edu.vn")


def test_hosts_from_text(tmp_path):
    f = tmp_path / "list.txt"
    f.write_text("https://ds.soict.hust.edu.vn/a\nsee https://Sami.hust.edu.vn and google.com\n"
                 '{"links": ["http://nxbbk.hust.edu.vn/x"]}\n', encoding="utf-8")
    assert d.from_text_files([f]) == {"ds.soict.hust.edu.vn", "sami.hust.edu.vn", "nxbbk.hust.edu.vn"}


class _Resp(io.BytesIO):
    def __init__(self, body, url, ctype="text/html; charset=utf-8", status=200):
        super().__init__(body.encode())
        self.status, self._url, self.headers = status, url, {"Content-Type": ctype}

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _probe(monkeypatch, host, body, final=None, ctype="text/html"):
    monkeypatch.setattr(d, "resolves", lambda h: True)
    monkeypatch.setattr(d.urllib.request, "urlopen",
                        lambda req, timeout, **kw: _Resp(body, final or req.full_url, ctype))
    return d.probe(host, 5)


def test_probe_verdicts(monkeypatch):
    page = "<title>Viện Toán</title>" + "<p>tin tức đào tạo</p>" * 300
    r = _probe(monkeypatch, "sami.hust.edu.vn", page)
    assert r["verdict"] == "live" and r["title"] == "Viện Toán"
    assert _probe(monkeypatch, "x.hust.edu.vn", page, final="https://hust.edu.vn/")["verdict"] == "redirect"
    login = '<title>Login</title><form><input type="password"></form>'
    assert _probe(monkeypatch, "x.hust.edu.vn", login)["verdict"] == "login"
    assert _probe(monkeypatch, "x.hust.edu.vn", "{}", ctype="application/json")["verdict"] == "error"
    assert d.probe("ctt.hust.edu.vn", 5)["verdict"] == "excluded"
    monkeypatch.setattr(d, "resolves", lambda h: False)
    assert d.probe("nope.hust.edu.vn", 5)["verdict"] == "no_dns"


def test_spider_merges_seeds_file(tmp_path):
    f = tmp_path / "seeds.txt"
    f.write_text("# comment\nsami.hust.edu.vn\nhttps://nxbbk.hust.edu.vn/\nsoict.hust.edu.vn\nexample.com\n\n",
                 encoding="utf-8")
    assert read_seeds_file(f) == ["sami.hust.edu.vn", "nxbbk.hust.edu.vn", "soict.hust.edu.vn"]
    urls = default_start_urls(f)
    assert urls[0] == "https://hust.edu.vn/"
    assert "https://sami.hust.edu.vn/" in urls and "https://nxbbk.hust.edu.vn/" in urls
    assert urls == ["https://hust.edu.vn/", "https://sami.hust.edu.vn/", "https://nxbbk.hust.edu.vn/",
                    "https://soict.hust.edu.vn/"]
    # no hand-written host list any more: without discovery output, only the root domain
    assert not hasattr(hust, "SUBDOMAIN_SEEDS")
    assert default_start_urls(tmp_path / "missing.txt") == default_start_urls("") == ["https://hust.edu.vn/"]


def test_infra_hosts_are_never_seeds(monkeypatch):
    for h in ("crl-root-ca", "intermediate-ca", "hosting-cwp152", "bkoffice-api", "baotri", "test", "hust-dev",
              "drive", "lms-sepd", "lms.fintech", "pdf-signer.bksign"):
        assert d.is_infra(f"{h}.hust.edu.vn"), h
    for h in ("hust.edu.vn", "nxbbk.hust.edu.vn", "khcn.hust.edu.vn", "ds.soict.hust.edu.vn", "en.bme.hust.edu.vn"):
        assert not d.is_infra(h), h
    page = "<title>x</title>" + "<p>nội dung</p>" * 300
    assert _probe(monkeypatch, "hosting.hust.edu.vn", page)["verdict"] == "infra"
