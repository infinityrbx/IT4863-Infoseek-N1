#!/usr/bin/env bash
# Deploy Infoseek on infinity-server. Run by the self-hosted GitHub runner (see deploy/README.md),
# from the root of a checkout of this repository. Safe to run by hand too:
#     INFOSEEK_ROOT=~/infoseek bash deploy/deploy.sh
#
# What it does:
#   1. copies the crawler code to $ROOT/crawler and the search engine to $ROOT/search-engine,
#      never touching judgments, fitted weights, results or the Python environment on the server
#   2. installs requirements into the server's .venv-docker (no-op when nothing changed)
#   3. rebuilds the index when REBUILD_INDEX=true
#   4. restarts the infoseek-web container and checks that search answers, then pools the
#      top 10 of every run for every query so the /judge page has pages to judge
#   5. restarts the crawler dashboard (infoseek-crawler) if it exists and no crawl is running in it
set -euo pipefail

ROOT=${INFOSEEK_ROOT:-/home/ruven/infoseek}
SRC=${GITHUB_WORKSPACE:-$(pwd)}
PY_IMAGE=python:3.13-slim
[ -d "$ROOT/search-engine" ] || { echo "no $ROOT/search-engine: is the server set up?"; exit 1; }
OWNER=$(stat -c %u:%g "$ROOT")   # files stay owned by the server user, not by the runner

echo "== 1. copy code from $SRC to $ROOT"
tar -C "$SRC" --exclude=./.git --exclude=./.github --exclude=./search-engine --exclude=./deploy -cf - . \
  | tar -C "$ROOT/crawler" -xf -
# Server-only state that must survive every deploy:
tar -C "$SRC/search-engine" \
    --exclude=./eval/qrels.tsv --exclude=./eval/pool.json --exclude='./eval/job.*' --exclude=./eval/runs --exclude='./eval/results*.md' \
    --exclude=./weights.json --exclude='./.venv*' --exclude=./data/index_report.json -cf - . \
  | tar -C "$ROOT/search-engine" -xf -
chown -R "$OWNER" "$ROOT/crawler" "$ROOT/search-engine"

in_python() {  # run a command in the search-engine folder with the server's Python environment
  docker run --rm --network host --user "$OWNER" -e HOME=/tmp -e PYTHONWARNINGS=ignore \
    -v "$ROOT:$ROOT" -w "$ROOT/search-engine" "$PY_IMAGE" "$@"
}

echo "== 2. requirements"
in_python .venv-docker/bin/pip install -q --disable-pip-version-check -r requirements.txt

# An index built before the chapter-4 runs (V1-V4) has no lnc fields or cosine norms: rebuild it once.
if [ "${REBUILD_INDEX:-false}" != "true" ] && ! in_python python3 -c "
import json, sys, urllib.request
m = json.load(urllib.request.urlopen('http://127.0.0.1:9200/hust/_mapping'))
sys.exit(0 if 'cos_norm' in json.dumps(m) else 1)" 2>/dev/null; then
  echo "== 3. the index has no lnc cosine norms yet (V1-V4 need them): rebuilding it"
  REBUILD_INDEX=true
fi

if [ "${REBUILD_INDEX:-false}" = "true" ]; then
  echo "== 3. rebuild the index"
  in_python .venv-docker/bin/python build_index.py
else
  echo "== 3. index kept (run the workflow by hand with 'rebuild index' to rebuild it)"
fi

restart_dashboard() {  # the crawler dashboard (deploy/README.md), only once it has been set up
  if ! docker inspect infoseek-crawler >/dev/null 2>&1; then
    echo "== 5. no infoseek-crawler container: dashboard not set up, skipped"
    return 0
  fi
  # restarting would kill a crawl started from the dashboard, so leave it running on the old code
  busy=$(docker exec infoseek-crawler python3 -c "
import json, urllib.request
print(json.load(urllib.request.urlopen('http://127.0.0.1:8089/api/runs')).get('current') or '')" 2>/dev/null || true)
  if [ -n "$busy" ]; then
    echo "== 5. job $busy is running in the dashboard: not restarting infoseek-crawler (restart it by hand later)"
    return 0
  fi
  echo "== 5. restart infoseek-crawler"
  docker restart infoseek-crawler >/dev/null
}

pool_for_judging() {  # the /judge page needs the top 10 of every run for every query; judging stays manual
  echo "== 4b. pool the top 10 of every run for judging"
  if in_python .venv-docker/bin/python evaluate.py pool | tail -2; then :; else
    echo "   pooling failed (the site is deployed anyway); use 'Tạo lại pool' on /judge"
  fi
}

echo "== 4. restart infoseek-web"
docker restart infoseek-web >/dev/null
for i in $(seq 1 30); do
  if docker exec infoseek-web python3 -c "
import json, urllib.request
r = json.load(urllib.request.urlopen('http://127.0.0.1:8088/api/search?q=hoc+phi&k=1'))
assert r['hits'], 'search returned nothing'
print('search OK:', r['hits'][0]['_source']['title'])" 2>/dev/null; then
    echo "deployed $(git -C "$SRC" rev-parse --short HEAD 2>/dev/null || echo '')"
    pool_for_judging
    restart_dashboard
    exit 0
  fi
  sleep 2
done
echo "infoseek-web did not answer after the restart; last log lines:"
docker logs --tail 30 infoseek-web
exit 1
