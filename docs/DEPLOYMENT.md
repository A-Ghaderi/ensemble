# Deploying Ensemble

## Single host (recommended for teams up to ~200 agents)

```bash
pip install "ensemble-agents[all]"
export ENSEMBLE_ADMIN_TOKEN=...            # keep secret; needed only to create projects
export ENSEMBLE_DB=/var/lib/ensemble/ensemble.db
ensemble serve --host 127.0.0.1 --port 8787
```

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

Each release publishes an image to GitHub Container Registry (see [RELEASING.md](../RELEASING.md)):

```bash
docker run -d --name ensemble -p 8787:8787 -v ensemble-data:/data \
  -e ENSEMBLE_ADMIN_TOKEN=... ghcr.io/<owner>/ensemble:0.1.0
```

Or build it yourself with `docker build -t ensemble .`. The image runs as an unprivileged user and
keeps its database in the `/data` volume. It includes the `server`, `semantic` and `github` extras, and
has a health check on `/api/v1/health`.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `ENSEMBLE_DB` | `./ensemble.db` | SQLite file (WAL mode). Back it up with `sqlite3 ensemble.db ".backup backup.db"`. |
| `ENSEMBLE_ADMIN_TOKEN` | generated per process | Required to create projects / rotate join codes. |
| `ENSEMBLE_CORS_ORIGINS` | – | Comma-separated origins, if the dashboard is served elsewhere. |
| `ENSEMBLE_SEMANTIC` | `auto` | `off` disables the Claude semantic judge. |
| `ENSEMBLE_JUDGE_MODEL` | `claude-opus-5-5` | Model for the semantic judge. |
| `ANTHROPIC_API_KEY` | – | Enables the semantic judge. |
| `ENSEMBLE_RATE_LIMIT` | `30` | Sustained requests per second per member (burst 600; with a custom value, burst is 20x). `0` disables. Messages have their own limit: 30 a minute, burst 10. |
| `ENSEMBLE_GITHUB_APP_ID` | – | Enables the GitHub App (see below). |
| `ENSEMBLE_GITHUB_PRIVATE_KEY` / `ENSEMBLE_GITHUB_PRIVATE_KEY_PATH` | – | The App's PEM private key, inline or as a file path. |
| `ENSEMBLE_GITHUB_WEBHOOK_SECRET` | – | Verifies `X-Hub-Signature-256` on webhooks. Without it, webhooks are refused. |
| `ENSEMBLE_GITHUB_API` | `https://api.github.com` | GitHub Enterprise Server: `https://<host>/api/v3`. |
| `ENSEMBLE_GITHUB_REFRESH_SECONDS` | `60` | How often open pull requests are re-reviewed when the team's work changes. |

Client side:

| Variable | Purpose |
|---|---|
| `ENSEMBLE_SERVER`, `ENSEMBLE_PROJECT`, `ENSEMBLE_TOKEN` | Override repo config / stored credentials (CI). |
| `ENSEMBLE_FAIL_MODE` | `open` (default) or `closed`: what hooks do when the server is unreachable. |
| `ENSEMBLE_DEBUG=1` | Hooks log to `~/.config/ensemble/hook.log`. |
| `ENSEMBLE_DAEMON=off` | Don't start the per-checkout daemon (also: `"daemon": false` in `.ensemble/prefs.json`). Hooks then talk to the server directly. |
| `ENSEMBLE_RUNTIME_DIR` | Where daemon sockets live (default `$XDG_RUNTIME_DIR/ensemble`, else a private dir under `$TMPDIR`). |

## GitHub App (optional)

The App puts Ensemble's view on every pull request: an **Ensemble** check run, and one comment that
is kept up to date, listing the teammates whose unmerged work overlaps the PR. Each entry says
whether that overlap is a *certain* or *likely* merge conflict, or concerns the same symbols or
declared intent. It re-reviews open PRs when the team's work changes, not only on push.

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

The PR's author is matched to an Ensemble member through the branch: the member whose workspace
reports the PR's head branch. Check conclusions are `success` (no overlaps), `neutral`
(overlaps to coordinate on), or `failure` (a high-severity finding under the `strict` policy). Make the check
required in branch protection if you want it to gate merges. Ensemble reads the PR's diff only to
work out which line ranges changed. It stores paths, line ranges and blob ids, never code.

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

## Scaling notes

A single SQLite writer comfortably handles thousands of tool calls per minute. Multi-instance
deployments need the Postgres backend on the roadmap. Only `server/storage/` (connection, schema, repositories) and the SQL dialect change. The
service layer is storage-agnostic, and the SSE stream already reads from the durable event log rather
than in-process memory.
