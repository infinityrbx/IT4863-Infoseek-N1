"""Run the evaluate.py steps from the judging page, one at a time, in the background.

The page can start three jobs:
    pool   python3 evaluate.py pool                     (top 10 of every run for every query)
    fit    python3 evaluate.py fit, then pool again     (the fitted V3/V4 may rank new pages)
    eval   python3 evaluate.py eval --split <split>     (metrics table -> eval/results*.md)

Judging itself stays manual. Output goes to eval/job.log, and the state to eval/job.json.
"""
from __future__ import annotations

import datetime
import json
import os
import secrets
import subprocess
import sys
import threading

from common import HERE

EVAL = os.path.join(HERE, "eval")
LOG = os.path.join(EVAL, "job.log")
STATE = os.path.join(EVAL, "job.json")
SPLITS = ("train", "test", "all")

# Token required by every POST: it is written into judge.html, which only the password-protected
# /judge page serves, so another site can't start jobs through a logged-in browser.
TOKEN = os.environ.get("INFOSEEK_JUDGE_TOKEN") or secrets.token_urlsafe(24)

_lock = threading.Lock()
_busy = False


def steps(job: str, split: str = "test") -> list[list[str]]:
    py = [sys.executable, "-u", os.path.join(HERE, "evaluate.py")]
    if job == "pool":
        return [py + ["pool"]]
    if job == "fit":
        return [py + ["fit"], py + ["pool"]]
    if job == "eval":
        if split not in SPLITS:
            raise ValueError(f"unknown split {split}")
        return [py + ["eval", "--split", split]]
    raise ValueError(f"unknown job {job}")


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def _write_state(st):
    os.makedirs(EVAL, exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False)
    os.replace(tmp, STATE)


def _read_state():
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _run(job, cmds, st):
    global _busy
    rc = 0
    with open(LOG, "w", encoding="utf-8") as log:
        for cmd in cmds:
            log.write(f"$ evaluate.py {' '.join(cmd[3:])}\n")
            log.flush()
            p = subprocess.Popen(cmd, cwd=HERE, stdout=log, stderr=subprocess.STDOUT,
                                 env=dict(os.environ, PYTHONWARNINGS="ignore"))
            rc = p.wait()
            if rc != 0:
                break
    with _lock:   # state first: status() treats running-but-not-busy as a job cut off by a restart
        _write_state(dict(st, running=False, finished=_now(), rc=rc))
        _busy = False


def start(job: str, split: str = "test") -> dict:
    global _busy
    cmds = steps(job, split)
    with _lock:
        if _busy:
            raise RuntimeError("another job is still running")
        _busy = True
        st = {"job": job, "split": split if job == "eval" else None, "running": True,
              "started": _now(), "finished": None, "rc": None}
        _write_state(st)
        open(LOG, "w").close()
    threading.Thread(target=_run, args=(job, cmds, st), daemon=True).start()
    return st


def results_file(split):
    return os.path.join(EVAL, "results.md" if split == "test" else f"results_{split}.md")


def status(split: str = "test", tail: int = 60) -> dict:
    with _lock:
        st = _read_state()
        busy = _busy
    if st.get("running") and not busy:
        st["running"] = False          # the server restarted while a job ran: it was cut off
        st["rc"] = st.get("rc") or "interrupted"
    log = ""
    if os.path.exists(LOG):
        with open(LOG, encoding="utf-8", errors="replace") as f:
            log = "".join(f.readlines()[-tail:])
    res = results_file(split if split in SPLITS else "test")
    results = open(res, encoding="utf-8").read() if os.path.exists(res) else ""
    weights = {}
    wf = os.path.join(HERE, "weights.json")
    if os.path.exists(wf):
        try:
            weights = json.load(open(wf, encoding="utf-8")).get("vsm", {})
        except ValueError:
            pass
    return {"job": st, "log": log, "results": results, "weights": weights}
