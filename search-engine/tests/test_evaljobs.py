import json
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import evaljobs  # noqa: E402
import pytest  # noqa: E402


@pytest.fixture
def jobs(tmp_path, monkeypatch):
    monkeypatch.setattr(evaljobs, "EVAL", str(tmp_path))
    monkeypatch.setattr(evaljobs, "LOG", str(tmp_path / "job.log"))
    monkeypatch.setattr(evaljobs, "STATE", str(tmp_path / "job.json"))
    monkeypatch.setattr(evaljobs, "_busy", False)
    return tmp_path


def wait_done(timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if not evaljobs.status()["job"].get("running"):
            return evaljobs.status()
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_steps_only_allow_the_three_jobs():
    assert [c[-1] for c in evaljobs.steps("fit")] == ["fit", "pool"]
    assert evaljobs.steps("eval", "train")[0][-3:] == ["eval", "--split", "train"]
    with pytest.raises(ValueError):
        evaljobs.steps("rm")
    with pytest.raises(ValueError):
        evaljobs.steps("eval", "../x")


def test_job_runs_in_background_and_reports(jobs, monkeypatch):
    slow = [sys.executable, "-c", "import time; print('pooling', flush=True); time.sleep(0.5)", "x"]
    monkeypatch.setattr(evaljobs, "steps", lambda job, split="test": [slow])
    st = evaljobs.start("pool")
    assert st["running"] and st["job"] == "pool"
    with pytest.raises(RuntimeError):
        evaljobs.start("eval")              # one job at a time
    s = wait_done()
    assert s["job"]["rc"] == 0 and "pooling" in s["log"]
    (jobs / "results.md").write_text("| Run | P@10 |\n| --- | --- |\n| V1 | 0.5 |\n")
    assert "V1" in evaljobs.status("test")["results"]


def test_failed_step_stops_the_job(jobs, monkeypatch):
    fail = [sys.executable, "-c", "raise SystemExit(3)", "x"]
    never = [sys.executable, "-c", "print('second step ran')", "x"]
    monkeypatch.setattr(evaljobs, "steps", lambda job, split="test": [fail, never])
    evaljobs.start("fit")
    s = wait_done()
    assert s["job"]["rc"] == 3 and "second step ran" not in s["log"]


def test_job_cut_off_by_a_restart_shows_interrupted(jobs):
    (jobs / "job.json").write_text(json.dumps({"job": "fit", "running": True}))
    s = evaljobs.status()
    assert s["job"]["running"] is False and s["job"]["rc"] == "interrupted"


def test_job_api_needs_the_page_token(jobs, monkeypatch):
    import search
    monkeypatch.setattr(evaljobs, "start", lambda job, split="test": {"job": job, "running": True})
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    threading.Thread(target=search.serve, args=(port,), daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            page = urllib.request.urlopen(base + "/judge").read().decode()
            break
        except OSError:
            time.sleep(0.05)
    assert evaljobs.TOKEN in page and "__JUDGE_TOKEN__" not in page

    def post(headers):
        req = urllib.request.Request(base + "/api/judge/job", data=b'{"job": "pool"}', headers=headers)
        try:
            return urllib.request.urlopen(req).status
        except urllib.error.HTTPError as e:
            return e.code

    assert post({}) == 403
    assert post({"X-Token": "wrong"}) == 403
    assert post({"X-Token": evaljobs.TOKEN, "Origin": "https://evil.example"}) == 403
    assert post({"X-Token": evaljobs.TOKEN, "Origin": f"http://127.0.0.1:{port}"}) == 200
    try:
        urllib.request.urlopen(base + "/api/judge/job")
        code = 200
    except urllib.error.HTTPError as e:
        code = e.code
    assert code == 403
