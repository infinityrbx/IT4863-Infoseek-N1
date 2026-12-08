# CI/CD

`.github/workflows/ci-cd.yml` has two jobs:

| Job | Runs on | When | What |
|---|---|---|---|
| Tests | GitHub (ubuntu-latest) | every push to `main` and every pull request | crawler tests, search-engine tests (no Elasticsearch needed), JavaScript check of the three web pages |
| Deploy | self-hosted runner on infinity-server | after Tests pass on a push to `main`, or when started by hand | `deploy/deploy.sh`: copy the code to `~/infoseek`, install requirements, restart `infoseek-web`, check that search answers, restart the crawler dashboard if no crawl is running in it |

To rebuild the index (after a new crawl is committed), open **Actions → CI/CD → Run workflow**, tick *Rebuild the Elasticsearch index*, and run it on `main`. Started by hand, the workflow deploys the branch you pick.

The deploy never overwrites what lives only on the server: the crawler dashboard's jobs (`crawler/output/runs/`), the promoted index input (`crawler/output/hust_pages.jsonl`), `eval/qrels.tsv` (judgments made at /judge), `eval/pool.json`, `eval/runs/`, `eval/results*.md`, `weights.json`, the `.venv-docker` environment and the Elasticsearch data.

## Crawler dashboard on infinity-server (one-time setup)

The dashboard (`dashboard/`, see the main README) runs as its own container, `infoseek-crawler`, next to `infoseek-web`. It listens on 127.0.0.1:8089 only and is published at https://infoseek.lattana.me/crawler/ behind the same password as /judge. Until this setup is done, the deploy simply skips it.

1. Start the container (`ssh infinity-server`). It makes `crawler/.venv-docker` with the crawler's requirements on first start, and reuses it afterwards. `--network host` lets it reach Elasticsearch for "Rebuild search index".
   ```bash
   docker run -d --name infoseek-crawler --restart unless-stopped --network host \
     --user "$(stat -c %u:%g ~/infoseek)" -e HOME=/tmp \
     -v /home/ruven/infoseek:/home/ruven/infoseek -w /home/ruven/infoseek/crawler \
     python:3.13-slim sh -c '[ -x .venv-docker/bin/python ] || python -m venv .venv-docker; \
       .venv-docker/bin/pip install -q --disable-pip-version-check -r requirements.txt && \
       exec .venv-docker/bin/python dashboard/server.py --port 8089'
   docker logs -f infoseek-crawler        # wait for "Crawler dashboard on http://127.0.0.1:8089/"
   ```
2. Add it to the Caddyfile, inside the `infoseek.lattana.me { ... }` block and above the existing `reverse_proxy 127.0.0.1:8088`. Reuse the bcrypt hash of the /judge password (or make a new one with `caddy hash-password`). Every path under /crawler needs the password, the page and its API alike.
   ```caddy
   redir /crawler /crawler/
   handle_path /crawler/* {
       basic_auth {
           rb <bcrypt hash>
       }
       reverse_proxy 127.0.0.1:8089
   }
   ```
   Then `caddy validate --config /etc/caddy/Caddyfile && sudo systemctl reload caddy` (or however Caddy runs there).
3. Check: `curl -sI https://infoseek.lattana.me/crawler/` answers 401, and the page opens with the password.

Protection, in layers: the port is bound to 127.0.0.1, so only Caddy reaches it; Caddy asks for the password on every request; and every action (start, pause, stop, kill, delete, promote, rebuild, merge, upload) needs a token that is only in the page itself, and is refused when another site's Origin sends it, so a malicious page can't use your logged-in browser to start a crawl. Crawls always use the polite settings in `ircrawler/settings.py`: the dashboard can only set a page limit, a time limit and the HTTP cache.

A deploy restarts `infoseek-crawler` to load new code, except while a crawl is running in it (restarting would cut the crawl off). After such a deploy, restart it by hand once the crawl is done: `docker restart infoseek-crawler`. A crawl cut off by a restart shows as *interrupted* and can be resumed.

To remove it: `docker rm -f infoseek-crawler`, and delete the Caddy block.

## The runner on infinity-server

The runner is a Docker container (`myoung34/github-runner`), so it needs no sudo and restarts with Docker after a reboot. It sees `~/infoseek` and the Docker socket, which is how it restarts `infoseek-web`. It connects out to GitHub, so no port is opened.

One-time setup. On the Mac, get a registration token (valid for 1 hour):

```bash
gh api -X POST repos/infinityrbx/IT4863-Infoseek-N1/actions/runners/registration-token --jq .token
```

On the server (`ssh infinity-server`):

```bash
docker run -d --name infoseek-runner --restart unless-stopped --network host \
  -e REPO_URL=https://github.com/infinityrbx/IT4863-Infoseek-N1 \
  -e RUNNER_TOKEN=<token> -e RUNNER_NAME=infinity-server -e LABELS=infinity-server \
  -e RUNNER_SCOPE=repo -e RUNNER_WORKDIR=/tmp/runner/work \
  -e CONFIGURED_ACTIONS_RUNNER_FILES_DIR=/runner/data -e DISABLE_AUTOMATIC_DEREGISTRATION=true \
  -v infoseek-runner-data:/runner/data \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -v /home/ruven/infoseek:/home/ruven/infoseek \
  myoung34/github-runner:latest
docker logs -f infoseek-runner      # wait for "Listening for Jobs"
```

The runner then shows under **Settings → Actions → Runners**. To remove it: `docker rm -f infoseek-runner && docker volume rm infoseek-runner-data`, then delete it on that settings page.

## Security: this repository is public

A self-hosted runner on a public repository can be reached by pull requests from forks: a fork can add a workflow that targets the runner, and that code would run on infinity-server with access to Docker. The deploy job itself only runs for pushes to `main` and manual runs, but GitHub runs a pull request's own workflow files. Two protections:

1. Require approval before workflows run for outside contributors (done during setup):
   ```bash
   gh api -X PUT repos/infinityrbx/IT4863-Infoseek-N1/actions/permissions/fork-pr-contributor-approval -f approval_policy=all_external_contributors
   ```
   Then never approve a fork's run without reading its `.github/` changes.
2. Simpler and safer: make the repository private (**Settings → General → Danger zone**) and add group members as collaborators.
