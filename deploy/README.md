# CI/CD

`.github/workflows/ci-cd.yml` has two jobs:

| Job | Runs on | When | What |
|---|---|---|---|
| Tests | GitHub (ubuntu-latest) | every push to `main` and every pull request | crawler tests, search-engine tests (no Elasticsearch needed), JavaScript check of the two web pages |
| Deploy | self-hosted runner on infinity-server | after Tests pass on a push to `main`, or when started by hand | `deploy/deploy.sh`: copy the code to `~/infoseek`, install requirements, restart `infoseek-web`, check that search answers |

To rebuild the index (after a new crawl is committed), open **Actions → CI/CD → Run workflow**, tick *Rebuild the Elasticsearch index*, and run it on `main`. Started by hand, the workflow deploys the branch you pick.

The deploy never overwrites what lives only on the server: `eval/qrels.tsv` (judgments made at /judge), `eval/pool.json`, `eval/runs/`, `eval/results*.md`, `weights.json`, the `.venv-docker` environment and the Elasticsearch data.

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
