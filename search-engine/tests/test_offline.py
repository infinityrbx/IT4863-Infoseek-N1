"""Tests that need no Elasticsearch:  python -m pytest search-engine/tests  (from the repo root)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import build_index  # noqa: E402
import common  # noqa: E402
import evaluate  # noqa: E402
from links_from_cache import LinkParser  # noqa: E402


def test_fold_strips_vietnamese_diacritics():
    assert common.fold("Tuyển sinh Đại học") == "tuyen sinh dai hoc"
    assert common.terms("Điểm chuẩn, 2025!") == ["diem", "chuan", "2025"]


def test_runs_are_defined_and_r1_uses_vsm_fields():
    runs = common.runs()
    assert list(runs) == ["R1", "R2", "R3", "R4", "R5"]
    q = common.build_query("hoc phi", runs["R1"])
    fields = q["bool"]["should"][0]["multi_match"]["fields"]
    assert all(".vsm" in f for f in fields)


def test_r4_adds_pagerank_and_host_filter():
    q = common.build_query("điểm chuẩn", common.runs()["R4"], host="ts.hust.edu.vn")
    fs = q["function_score"]
    assert fs["functions"][0]["field_value_factor"]["field"] == "pagerank"
    assert fs["query"]["bool"]["filter"] == [{"term": {"host": "ts.hust.edu.vn"}}]


def test_metrics_on_a_toy_ranking():
    judged = {"a": 2, "b": 0, "c": 1}
    m = evaluate.metrics(["a", "b", "c", "x"], judged, k=10)
    assert abs(m["P@10"] - 0.2) < 1e-9          # 2 relevant in the top 10
    assert abs(m["MAP"] - (1 + 2 / 3) / 2) < 1e-9
    assert m["MRR"] == 1.0
    assert 0 < m["nDCG@10"] < 1
    assert evaluate.metrics(["a", "c"], judged)["nDCG@10"] == 1.0


def test_randomization_test_identical_runs():
    assert evaluate.randomization_test([0.5, 0.7, 0.2], [0.5, 0.7, 0.2]) == 1.0


def test_pagerank_mean_is_one_and_hub_wins():
    nodes = ["a", "b", "c", "d"]
    pr = build_index.pagerank(nodes, {("a", "d"), ("b", "d"), ("c", "d"), ("d", "a")})
    assert abs(sum(pr.values()) / len(nodes) - 1) < 1e-6
    assert max(pr, key=pr.get) == "d"


def test_exact_duplicates_are_found():
    text = " ".join(f"word{i}" for i in range(200))
    pages = {"https://x/a": {"title": "A", "text": text}, "https://x/b": {"title": "B", "text": text}}
    assert build_index.find_duplicates(pages) == {"https://x/b": ("https://x/a", "exact")}


def test_link_parser_reads_anchor_text_and_alt():
    p = LinkParser()
    p.feed('<base href="https://hust.edu.vn/"><a href="/ts">Tuyển <b>sinh</b></a><a href="x"><img alt="Logo"></a>')
    assert p.base == "https://hust.edu.vn/"
    assert [(h, "".join(t).strip(), alt) for h, t, alt in p.links] == [("/ts", "Tuyển sinh", ""), ("x", "", "Logo")]


def test_load_pages_merges_extra_files(tmp_path):
    import json
    main, extra = tmp_path / "hust_pages.jsonl", tmp_path / "extra_mac_pages.jsonl"
    main.write_text(json.dumps({"url": "https://hust.edu.vn/a", "title": "main"}) + "\n", encoding="utf-8")
    extra.write_text("".join(json.dumps(p) + "\n" for p in [
        {"url": "https://hust.edu.vn/a", "title": "extra copy"},
        {"url": "https://ts.hust.edu.vn/", "title": "ts"},
        {"url": "https://ts.hust.edu.vn/empty"}]), encoding="utf-8")
    pages = build_index.load_pages([str(main), str(extra)])
    assert sorted(p["title"] for p in pages.values()) == ["main", "ts"]
