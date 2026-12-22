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


def test_all_runs_are_listed_unless_turned_off(monkeypatch):
    monkeypatch.delenv("INFOSEEK_ALL_RUNS", raising=False)
    assert list(common.runs()) == ["V1", "V2", "V3", "V4", "R1", "R2", "R3", "R4", "R5"]
    monkeypatch.setenv("INFOSEEK_ALL_RUNS", "0")
    assert list(common.runs()) == ["V1", "V2", "V3", "V4"]
    assert all(r["sim"] == "lnc" for r in common.runs().values())
    assert common.FIRST_RUN == "V1" and common.BASELINE_RUN == "V1"
    assert list(common.runs(include_hidden=True))[4:] == ["R1", "R2", "R3", "R4", "R5"]
    monkeypatch.setenv("INFOSEEK_ALL_RUNS", "1")
    assert "R2" in common.runs()


def test_zone_weights_sum_to_one(monkeypatch, tmp_path):
    monkeypatch.setattr(common, "WEIGHTS_FILE", str(tmp_path / "w.json"))
    assert abs(sum(common.runs()["V3"]["zones"].values()) - 1) < 1e-9
    (tmp_path / "w.json").write_text('{"vsm": {"zones": {"title": 2, "content": 2, "h1": 0, "anchor": 0, "description": 0}, "g": 0.3}}')
    v = common.load_vsm_weights()
    assert v["zones"] == {"title": 0.5, "content": 0.5} and v["g"] == 0.3


def test_lnc_query_is_sum_of_normalized_zone_cosines(monkeypatch):
    monkeypatch.setattr(common, "query_norms", lambda q, zones: {"title": 2.0, "content": 4.0})
    monkeypatch.setattr(common, "collection_stats", lambda: {"pivot": {"title": 5.0, "content": 50.0}, "in_max": 9.0})
    run = {"sim": "lnc", "zones": {"title": 0.3, "content": 0.7}, "slope": 0.75, "phrase": 0.1, "g": 0.2}
    q = common.build_query("điểm chuẩn", run, host="ts.hust.edu.vn")
    inner = q["script_score"]["query"]["bool"]
    title, content, phrase = inner["should"]
    assert title["script_score"]["query"] == {"match": {"title.lnc": "điểm chuẩn"}}
    assert abs(title["script_score"]["boost"] - 0.3 / 2.0) < 1e-12          # g_i / ||q||
    assert content["script_score"]["script"]["params"] == {"f": "cos_norm.content", "slope": 0.75, "piv": 50.0}
    assert phrase["constant_score"]["boost"] == 0.1
    assert inner["filter"] == [{"term": {"host": "ts.hust.edu.vn"}}]
    assert q["script_score"]["script"]["params"] == {"w": 0.2, "in_max": 9.0}   # net score g(d)
    assert "inlinks" in q["script_score"]["script"]["source"]   # g(d) from in-links, not PageRank


def test_r4_adds_pagerank_and_host_filter():
    q = common.build_query("điểm chuẩn", common.runs(include_hidden=True)["R4"], host="ts.hust.edu.vn")
    fs = q["function_score"]
    assert fs["functions"][0]["field_value_factor"]["field"] == "pagerank"
    assert fs["query"]["bool"]["filter"] == [{"term": {"host": "ts.hust.edu.vn"}}]


def test_metrics_on_a_toy_ranking():
    judged = {"a": 2, "b": 0, "c": 1}
    m = evaluate.metrics(["a", "b", "c", "x"], judged, k=10)
    assert abs(m["P@10"] - 0.2) < 1e-9          # 2 relevant in the top 10
    assert abs(m["R-Prec"] - 0.5) < 1e-9        # 1 of the top 2 (R = 2 relevant) is relevant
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
    assert build_index.find_duplicates(pages) == {"https://x/b": ("https://x/a", "exact", 1.0)}


def test_near_duplicates_carry_their_jaccard():
    words = [f"word{i}" for i in range(400)]
    near = words[:-4] + ["other1", "other2", "other3", "other4"]
    pages = {"https://x/a": {"title": "Same", "text": " ".join(words)},
             "https://x/b": {"title": "Same", "text": " ".join(near)}}
    kept, kind, score = build_index.find_duplicates(pages)["https://x/b"]
    assert (kept, kind) == ("https://x/a", "near") and 0.9 <= score < 1


def test_link_parser_reads_anchor_text_and_alt():
    p = LinkParser()
    p.feed('<base href="https://hust.edu.vn/"><a href="/ts">Tuyển <b>sinh</b></a><a href="x"><img alt="Logo"></a>')
    assert p.base == "https://hust.edu.vn/"
    assert [(h, "".join(t).strip(), alt) for h, t, alt in p.links] == [("/ts", "Tuyển sinh", ""), ("x", "", "Logo")]


def test_title_suggestions_can_be_turned_off(monkeypatch):
    called = []
    monkeypatch.setattr(common, "es", lambda *a, **k: called.append(a))
    monkeypatch.setattr(common, "SUGGEST_ENABLED", False)
    assert common.suggest("tuyển sinh") == [] and not called


def test_edit_distance_counts_a_swap_as_one_edit():
    assert common.edit_distance("sihn", "sinh") == 1
    assert common.edit_distance("tuyenr", "tuyen") == 1
    assert common.edit_distance("hocc", "hoac") == 1
    assert common.edit_distance("dkhp", "diep") == 2


def test_untelex_drops_accent_keys_left_in():
    assert common.untelex("tuyenr") == "tuyen"
    assert common.untelex("hocj") == "hoc"
    assert common.untelex("tieesng") == "tieng"
    assert common.untelex("dduowngf") == "duong"
    assert common.untelex("kys") == "ky"
    assert common.untelex("sinh") == "sinh"


def test_did_you_mean_is_quiet_when_elasticsearch_fails(monkeypatch):
    def down(*a, **k):
        raise SystemExit("Can't reach Elasticsearch")
    monkeypatch.setattr(common, "es", down)
    common.did_you_mean.cache_clear()
    assert common.did_you_mean("tuyenr sinh") is None


def test_did_you_mean_can_be_turned_off(monkeypatch):
    called = []
    monkeypatch.setattr(common, "es", lambda *a, **k: called.append(a))
    monkeypatch.setattr(common, "SPELL_ENABLED", False)
    common.did_you_mean.cache_clear()
    assert common.did_you_mean("tuyenr sinh") is None and not called


def test_did_you_mean_skips_numbers_and_codes(monkeypatch):
    called = []
    monkeypatch.setattr(common, "es", lambda *a, **k: called.append(a))
    common.did_you_mean.cache_clear()
    assert common.did_you_mean("K70 2025") is None and not called
