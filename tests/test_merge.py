"""scripts/merge_pages.py: one record per page, best copy wins."""
import gzip
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import merge_pages  # noqa: E402


def _write(path, recs, tail=""):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "wt", encoding="utf-8") as f:
        f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in recs)
        f.write(tail)


def test_merge_keeps_best_copy_per_page(tmp_path):
    server = tmp_path / "server.jsonl"
    mac = tmp_path / "mac_pages.jsonl.gz"
    _write(server, [
        {"url": "https://hust.edu.vn/a", "status": 200, "text": "short", "fetched_at": "2026-12-05T10:00:00"},
        {"url": "https://sdh.hust.edu.vn/x", "status": 200, "text": "sdh page", "fetched_at": "2026-12-05T10:00:00"},
        {"url": "https://hust.edu.vn/b", "status": 404, "text": "", "fetched_at": "2026-12-05T10:00:00"},
    ], tail='{"url": "https://broken')
    _write(mac, [
        {"url": "http://www.hust.edu.vn/a/?utm_source=x", "status": 200, "text": "much longer text", "fetched_at": "2026-12-04"},
        {"url": "https://hust.edu.vn/b", "status": 200, "text": "now it works", "fetched_at": "2026-12-04"},
        {"url": "https://ts.hust.edu.vn/", "host": "ts.hust.edu.vn", "status": 200, "text": "tuyển sinh", "fetched_at": "2026-12-05"},
        {"url": "https://sdh.hust.edu.vn/x", "status": 200, "text": "sdh page", "fetched_at": "2026-12-01"},
        {"title": "no url"},
    ])
    out = tmp_path / "merged_pages.jsonl"
    s = merge_pages.merge([server, mac], out)
    rows = {r["url"]: r for r in map(json.loads, out.read_text(encoding="utf-8").splitlines())}
    assert s["pages"] == len(rows) == 4
    assert rows["http://www.hust.edu.vn/a/?utm_source=x"]["text"] == "much longer text"   # more text wins
    assert rows["https://hust.edu.vn/b"]["status"] == 200                                  # 200 beats 404
    assert rows["https://sdh.hust.edu.vn/x"]["fetched_at"] == "2026-12-05T10:00:00"       # tie: newest fetch
    assert "https://ts.hust.edu.vn/" in rows
    a, b = s["inputs"]
    assert (a["read"], a["bad_lines"], a["new"], a["kept"]) == (3, 1, 3, 1)
    assert (b["read"], b["no_url"], b["replaced"], b["duplicates"], b["new"], b["kept"]) == (5, 1, 2, 1, 1, 3)
    summ = json.loads((tmp_path / "merged_summary.json").read_text(encoding="utf-8"))
    assert summ["content_pages_by_host"]["ts.hust.edu.vn"] == 1 and summ["pages"] == 4
    assert not list(tmp_path.glob("*.tmp"))
    assert rows["https://ts.hust.edu.vn/"]["source"] == "mac" and rows["https://hust.edu.vn/b"]["source"] == "mac"
    assert rows["https://sdh.hust.edu.vn/x"]["source"] == "server"
    assert summ["content_pages_by_source"] == {"mac": 3, "server": 1}


def test_merge_labels_sources_and_drops_trap_pages(tmp_path):
    run = tmp_path / "runs" / "20261205-101750-hust" / "pages.jsonl"
    run.parent.mkdir(parents=True)
    imp = tmp_path / "imports" / "ts_mac_pages.jsonl"
    imp.parent.mkdir()
    _write(run, [{"url": "https://hust.edu.vn/a", "status": 200, "text": "a"},
                 {"url": "https://iet.hust.edu.vn/vi/workcalendar/x/Tuan-4-2034/", "status": 200, "text": "week"}])
    _write(imp, [{"url": "https://ts.hust.edu.vn/p", "status": 200, "text": "p"},
                 {"url": "https://ts.hust.edu.vn/training-cate/x?alphabet=B&thtp=d07", "status": 200, "text": "f"},
                 {"url": "https://hust.edu.vn/old", "status": 200, "text": "o", "source": "import nov23"}])
    out = tmp_path / "merged_pages.jsonl"
    s = merge_pages.merge([run, imp], out)
    rows = {r["url"]: r["source"] for r in map(json.loads, out.read_text(encoding="utf-8").splitlines())}
    assert rows == {"https://hust.edu.vn/a": "run 20261205-101750-hust", "https://ts.hust.edu.vn/p": "import ts_mac",
                    "https://hust.edu.vn/old": "import nov23"}          # an earlier merge's source is kept
    assert [i["dropped_by_rules"] for i in s["inputs"]] == [1, 1]
    assert len(merge_pages.merge([run, imp], tmp_path / "all_pages.jsonl", apply_rules=False)["inputs"]) == 2
    assert sum(1 for _ in (tmp_path / "all_pages.jsonl").open()) == 5


def test_update_index_adds_new_pages_and_keeps_old(tmp_path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import update_index
    out = tmp_path / "output"
    out.mkdir()
    main = out / "hust_pages.jsonl"
    main.write_text("\n".join(json.dumps(r) for r in [
        {"url": "https://a.hust.edu.vn/1", "status": 200, "text": "old", "source": "run R1"},
        {"url": "https://a.hust.edu.vn/2", "status": 200, "text": "only in the index"}]) + "\n")
    new = out / "runs" / "R2" / "pages.jsonl"
    new.parent.mkdir(parents=True)
    new.write_text("\n".join(json.dumps(r) for r in [
        {"url": "https://a.hust.edu.vn/1", "status": 200, "text": "newer and longer"},
        {"url": "https://a.hust.edu.vn/3", "status": 200, "text": "new page"}]) + "\n")
    s = update_index.update([new], output=out)
    recs = {r["url"]: r for r in map(json.loads, main.read_text().splitlines())}
    assert s["pages"] == 3 and len(recs) == 3
    assert recs["https://a.hust.edu.vn/1"]["source"] == "run R2"          # better copy wins
    assert recs["https://a.hust.edu.vn/2"]["source"] == "main index"      # old page kept
    assert recs["https://a.hust.edu.vn/3"]["source"] == "run R2"
    assert (out / "hust_pages.prev.jsonl").exists()
    assert json.loads((out / "index_input.json").read_text())["source"] == "main index + run R2"
    with pytest.raises(ValueError):
        update_index.update([main], output=out)
