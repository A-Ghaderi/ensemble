# Deploying Ensemble

## Quickest: `ensemble deploy`

```bash
ensemble deploy compose --domain ensemble.example.com   # Docker host: server + Caddy (automatic HTTPS)
ensemble deploy fly --name acme-ensemble                 # Fly.io (HTTPS by Fly)
ensemble deploy render --name acme-ensemble              # Render Blueprint (HTTPS by Render)
```

Each writes a folder (`--dir`, default `ensemble-server/`) with the configuration and a fresh admin
token in `admin_token` (mode 0600; `.env` too for compose), then prints the commands to run and the
`ensemble up --server …` line for your repo. Every target runs a single instance: the database is
SQLite on a persistent volume. The image is `ghcr.io/a-ghaderi/ensemble:<version>`. Until a release
publishes it, build it with `docker build -t ensemble .` and pass `--image ensemble`.

## One machine: the server as a login service

`ensemble up --service` runs the server `ensemble up` manages as a launchd agent
(`~/Library/LaunchAgents/dev.ensemble.server.plist`) or a systemd user unit
(`~/.config/systemd/user/ensemble-server.service`). It starts at login and restarts after a crash
(within about 10 seconds). The service reads the admin token from its file, so the token is never in
the definition. `ensemble down` stops the server and removes the service. `ensemble up --judge
claude-code|auto|off` sets the semantic judge and remembers it for later restarts.

## Single host (recommended for teams up to ~200 agents)

```bash
pip install "ensemble-agents[all] @ git+https://github.com/A-Ghaderi/ensemble@v0.2.2"
export ENSEMBLE_ADMIN_TOKEN=...            # keep secret; needed only to create projects
export ENSEMBLE_DB=/var/lib/ensemble/ensemble.db
ensemble serve --host 127.0.0.1 --port 8787
```

Until the first release reaches PyPI, install from the repository as above; the shorter
`pip install "ensemble-agents[…]"` lines on this page work once it does.

Put it behind a TLS-terminating reverse proxy. SSE (`/api/v1/p/*/stream`) needs buffering
disabled. The server already sends `X-Accel-Buffering: no` for nginx.

```nginx
location / {
    proxy_pass http://127.0.0.1:8787;
    proxy_http_version 1.1;
    proxy_set_header Connection "";
    proxy_read_timeout 1h;
}
```

### systemd

```ini
[Unit]
Description=Ensemble coordination server
After=network.target

[Service]
Environment=ENSEMBLE_DB=/var/lib/ensemble/ensemble.db
EnvironmentFile=/etc/ensemble/env        # ENSEMBLE_ADMIN_TOKEN=..., ANTHROPIC_API_KEY=...
ExecStart=/opt/ensemble/.venv/bin/ensemble serve --host 127.0.0.1 --port 8787
Restart=always
User=ensemble

[Install]
WantedBy=multi-user.target
```

### Docker

Build the image with `docker build -t ensemble .`, then:

```bash
docker run -d --name ensemble -p 8787:8787 -v ensemble-data:/data \
  -e ENSEMBLE_ADMIN_TOKEN=... ensemble
```

Releases can also push it to GitHub Container Registry as `ghcr.io/<owner>/ensemble:<version>`, once
that is switched on ([RELEASING.md](../RELEASING.md)); releases so far have none. The image runs as an unprivileged user and
keeps its database in the `/data` volume. It includes the `server`, `semantic` and `github` extras, and
has a health check on `/api/v1/health`.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `ENSEMBLE_DB` | `./ensemble.db` | SQLite file (WAL mode). Back it up with `sqlite3 ensemble.db ".backup backup.db"`. Or PostgreSQL: `postgresql://user:password@host/db`, or `pgserver:/path/to/folder` for an embedded one (see [PostgreSQL](#postgresql-optional)). |
| `ENSEMBLE_ADMIN_TOKEN` | generated per process | Required to create projects / rotate join codes. `serve --admin-token-file PATH` reads it from a file instead. |
| `ENSEMBLE_CORS_ORIGINS` | – | Comma-separated origins, if the dashboard is served elsewhere. |
| `ENSEMBLE_SEMANTIC` | `auto` | `auto`: the Claude API judge when API credentials are present. `claude-code`: the judge runs through the `claude` CLI and its login (for a server on your own machine). `openai`: any OpenAI-compatible endpoint, such as a local model (needs `ENSEMBLE_JUDGE_URL` and `ENSEMBLE_JUDGE_MODEL`). `off`: word matching only. |
| `ENSEMBLE_CLAUDE_BIN` | `claude` on `PATH` | The Claude Code CLI for `ENSEMBLE_SEMANTIC=claude-code`. |
| `ENSEMBLE_JUDGE_MODEL` | `claude-opus-5-5` | Model for the semantic judge (required with `openai`, e.g. `qwen3:8b`). |
| `ENSEMBLE_JUDGE_URL` | – | With `ENSEMBLE_SEMANTIC=openai`: the API base, e.g. `http://localhost:11434/v1` (Ollama). |
| `ENSEMBLE_JUDGE_KEY` | – | With `ENSEMBLE_SEMANTIC=openai`: a bearer token, if the endpoint needs one. |
| `ANTHROPIC_API_KEY` | – | Enables the semantic judge. |
| `ENSEMBLE_RATE_LIMIT` | `30` | Sustained requests per second per member (burst 600; with a custom value, burst is 20x). `0` disables. Messages have their own limit: 30 a minute, burst 10. |
| `ENSEMBLE_GITHUB_APP_ID` | – | Enables the GitHub App (see below). |
| `ENSEMBLE_GITHUB_PRIVATE_KEY` / `ENSEMBLE_GITHUB_PRIVATE_KEY_PATH` | – | The App's PEM private key, inline or as a file path. |
| `ENSEMBLE_GITHUB_WEBHOOK_SECRET` | – | Verifies `X-Hub-Signature-256` on webhooks. Without it, webhooks are refused. |
| `ENSEMBLE_GITHUB_API` | `https://api.github.com` | GitHub Enterprise Server: `https://<host>/api/v3`. |
| `ENSEMBLE_GITHUB_CLIENT_ID` | – | Enables `ensemble login`: the client id of a GitHub OAuth App with **device flow** enabled (no secret needed; callback URL unused). Projects opt in with `ensemble settings --github-allow`. |
| `ENSEMBLE_GITHUB_WEB` | `https://github.com` | GitHub Enterprise Server: `https://<host>`. |
| `ENSEMBLE_GITHUB_REFRESH_SECONDS` | `60` | How often open pull requests are re-reviewed when the team's work changes. |

Client side:

| Variable | Purpose |
|---|---|
| `ENSEMBLE_SERVER`, `ENSEMBLE_PROJECT`, `ENSEMBLE_TOKEN` | Override repo config / stored credentials (CI). |
| `ENSEMBLE_FAIL_MODE` | `open` (default) or `closed`: what hooks do when the server is unreachable. |
| `ENSEMBLE_DEBUG=1` | Hooks log to `~/.config/ensemble/hook.log`. |
| `ENSEMBLE_DAEMON=off` | Don't start the per-checkout daemon (also: `"daemon": false` in `.ensemble/prefs.json`). Hooks then talk to the server directly. |
| `ENSEMBLE_RUNTIME_DIR` | Where daemon sockets live (default `$XDG_RUNTIME_DIR/ensemble`, else a private dir under `$TMPDIR`). |
| `ENSEMBLE_CREDENTIALS` | Credentials file (default `$XDG_CONFIG_HOME/ensemble/credentials.json`, i.e. `~/.config/ensemble/`). Point a shell at another file to act as a second member on the same machine. |
| `XDG_CONFIG_HOME` / `XDG_DATA_HOME` | Base folders for credentials (`~/.config/ensemble`) and for the server `ensemble up` runs (`~/.local/share/ensemble`: `server.db`, `admin_token`, `server.log`). |

## GitHub App (optional)

The App puts Ensemble's view on every pull request: an **Ensemble** check run, and one comment that
is kept up to date, listing the teammates whose unmerged work overlaps the PR. Each entry says
whether that overlap is a *certain* or *likely* merge conflict, or concerns the same symbols or
declared intent. Open PRs are also compared with each other, so PRs from people who don't use
Ensemble are covered too. With a model judge (see [Semantic overlap](GUIDE.md#semantic-overlap-optional)),
the comment also names work that the PR duplicates or contradicts: other open PRs and everyone's work in
progress, inferred included. It re-reviews open PRs when the team's work changes, not only on push.

1. Install the server with the extra: `pip install "ensemble-agents[github]"` (adds `cryptography`).
2. Register a GitHub App (Settings → Developer settings → GitHub Apps → New):
   * Webhook URL: `https://<your-ensemble-host>/api/v1/github/webhook`, with a random secret.
   * Repository permissions: **Checks: write**, **Pull requests: read**, **Issues: write**
     (PR comments), **Contents: read**.
   * Subscribe to events: **Pull request**.
3. Generate a private key and set `ENSEMBLE_GITHUB_APP_ID`, `ENSEMBLE_GITHUB_PRIVATE_KEY_PATH` and
   `ENSEMBLE_GITHUB_WEBHOOK_SECRET` on the server, then restart it.
4. Install the App on the repository, and link it to the project:
   `ensemble settings --github-repo owner/name` (admins; `--github-repo ""` unlinks).

The PR's author is matched to an Ensemble member through the branch (the member whose workspace
reports the PR's head branch), else through their GitHub account if they joined with `ensemble login`.
Check conclusions are `success` (no overlaps), `neutral` (overlaps to coordinate on), or `failure` (a
high-severity finding under the `strict` policy; the model judge's findings never fail a check). Make
the check required in branch protection if you want it to gate merges. Ensemble reads the PR's diff
to work out which line ranges and functions changed. It stores paths, line ranges, blob ids, the PR's
title and description, and the header lines of the definitions it adds (no bodies); with a model
judge, those go to the model.

## Slack or Discord alerts (optional)

`ensemble alerts slack|discord URL` (admin) stores an incoming-webhook URL per project in the
database. The server then needs outbound HTTPS to `hooks.slack.com` or `discord.com`; posts run in the
background and a failed post is logged, never retried. The URLs are secrets: back up and protect the
database accordingly.

## Security operations

* **Lost laptop, leaked token, someone leaving:** `ensemble revoke <name>` (project admins) kills their
  token and ends their sessions, claims and open streams immediately. Then run `ensemble join-code rotate`.
  Revoked members keep their name reserved, so nobody can rejoin as them.
* **Rotate your own token:** `ensemble token rotate` (the old token stops working at once), then
  `ensemble daemon restart`.
* **Watch for `safety.flagged` events** on the dashboard (also logged as warnings). They mean a member
  wrote something that reads like instructions to agents. Agents were shown it quoted with a warning,
  but a human should ask why.
* Rate limits are per server process and kept in memory. With several instances, each one limits on
  its own.

## CI / pre-commit

```yaml
# .pre-commit-config.yaml
- repo: local
  hooks:
    - id: ensemble-check
      name: ensemble check
      entry: ensemble check --staged
      language: system
      pass_filenames: false
```

`ensemble check` exits 1 when a changed file is covered by someone else's exclusive claim.

## PostgreSQL (optional)

SQLite is the default and is enough for most teams. To keep Ensemble's data in PostgreSQL instead
(your backups, your monitoring, a managed database), install the extra and point `ENSEMBLE_DB` (or
`ensemble serve --db`) at it:

```bash
pip install "ensemble-agents[server,postgres]"
ensemble serve --db "postgresql://ensemble:$PGPASSWORD@db.internal/ensemble"   # an existing server
ensemble serve --db pgserver:/var/lib/ensemble/pg                               # embedded: no server to run
```

`pgserver:` runs a PostgreSQL 16 that comes in a pip wheel (macOS, Linux; Python 3.12 or older: no 3.13 wheels yet), keeps its data in that
folder, and stops with Ensemble. The tables are created on first start, with the same schema as
SQLite (it is generated from the SQLite migrations, so the two can't drift apart). The whole service
test suite runs on both (`make test-postgres`). There is no tool to copy an existing SQLite database
over yet: start fresh, or keep SQLite.

## Scaling notes

A single SQLite writer comfortably handles thousands of tool calls per minute. Either backend serves
one Ensemble server process: several processes behind a load balancer would also need their live
streams woken across processes (for example Postgres `LISTEN/NOTIFY`), which is not built yet. The
service layer is storage-agnostic, and the SSE stream already reads from the durable event log rather
than in-process memory.
