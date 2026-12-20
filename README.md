# Ensemble

**A shared coordination brain for every coding agent on your project.**

Each contributor keeps their own agent (Claude Code, Codex, Cursor, …). Ensemble connects all of them
to one server that knows *who is working on what, right now*. It feeds that into every agent's
context **before** two agents collide.

```
sara's agent ─┐                                   ┌─ "aref's agent is migrating billing/money.py
mike's agent ─┼──►  Ensemble server  ──► hooks ───┤   (exclusive). Edit blocked — request a handoff."
aref's agent ─┘   sessions · intents · claims     └─ "sara changed invoice.py::compute_tax 2m ago —
                  edits · dep graph · decisions       re-read before editing."
```

## Why not just specs / AGENTS.md / git?

| Approach | Gap |
|---|---|
| Spec-driven dev, AGENTS.md | Static, and only advisory. It says what the system *should* be, not what 12 agents are doing to it *this minute*. |
| Git branches / worktrees | They isolate filesystems, but conflicts surface at merge time, and *semantic* conflicts never surface at all. |
| File locks | They serialize everything, crashed agents hold locks forever, and they're blind to "same file, different function". |

Ensemble combines the parts that work:

* **Hooks run every time**, unlike instructions the model may skip. Every edit is checked. Every
  agent gets a team briefing at start and live updates on every prompt.
* **Visibility by default, blocking by exception.** Only *exclusive* claims block. Every other overlap
  becomes precise, actionable context.
* **Symbol-level awareness.** Two agents editing different functions of one file is fine. The same
  function is a real conflict.
* **Dependency impact.** If you change `billing/money.py`, the agent working on a file that *imports* it
  hears about it.
* **Intents = shared plans.** Agents declare what they're about to do. Overlaps are found by
  scope, by symbol and by meaning (an optional Claude-powered semantic judge).
* **Leases, not locks.** Every claim has a TTL and is renewed by activity. Sessions that stop responding expire on their own.
* **Fail-open.** If the server is down, agents keep working (configurable to fail-closed).
* **Team decisions** form a living spec. They are injected into every new agent session.
* **Live dashboard** for the humans.

## Quick start

```bash
pip install "ensemble-agents[all]"          # or: pip install -e ".[all]" from this repo

# 1. Run the server (one per team; SQLite by default)
export ENSEMBLE_ADMIN_TOKEN=$(python -c "import secrets;print(secrets.token_urlsafe(24))")
ensemble serve --host 0.0.0.0 --port 8787 --db /var/lib/ensemble/ensemble.db

# 2. Project lead, inside the repo
ensemble init --server https://ensemble.internal:8787 --admin-token $ENSEMBLE_ADMIN_TOKEN \
              --name acme-shop --as aref
ensemble install            # writes .claude/settings.json hooks + .mcp.json
git add .ensemble/config.json .claude/settings.json .mcp.json && git commit -m "Join Ensemble"

# 3. Every teammate, inside their clone
ensemble join https://ensemble.internal:8787 --project <id> --code <join-code> --name sara
ensemble doctor             # verifies config, server, token, hooks, MCP
```

That's all. Start `claude` as usual: the agent now sees the team, and the team sees it.

```bash
ensemble status             # who is doing what
ensemble dashboard          # open the live dashboard
ensemble check --staged     # pre-commit / CI: fail if you touch someone's exclusive claim
ensemble conflicts          # merge conflicts predicted between your branch and teammates' unmerged work
```

## Live mode

The first Claude Code session in a checkout starts a small background process, `ensemble daemon`
(one per checkout, standard library only). It keeps the team's notes flowing in real time:

* **Pushed, not polled.** The daemon holds a server-sent-event stream open, so a teammate's message
  or a new conflict reaches your agent after its **next tool call**, not its next prompt. If something
  urgent arrives while the agent is finishing, it is asked to read it before stopping.
* **Edits outside agents count.** Saves from your editor, a formatter or a `git checkout` are
  noticed (by watching `git status`) and shared just like agent edits.
* **Merge conflicts, predicted.** The daemon reports which line ranges of which files your branch
  changed (never the code). The server compares them with everyone's unmerged work and warns both
  people when a real `git merge` would conflict. Measured accuracy is in [docs/EVALS.md](docs/EVALS.md).
* **No waiting on the network.** Edits and heartbeats go through the daemon in the background.

```bash
ensemble daemon status        # or start | stop | restart
ensemble install --statusline # show the team and urgent notes in Claude Code's status line
```

Turn it off with `ENSEMBLE_DAEMON=off` or `"daemon": false` in `.ensemble/prefs.json`. Hooks then
talk to the server directly. macOS and Linux only for now.

## GitHub App (optional)

Install the Ensemble GitHub App on the repository and every pull request gets an **Ensemble** check
plus one comment that is kept current. It lists teammates whose unmerged work overlaps the PR, and
whether a merge conflict is certain or likely. It updates when *their* work changes, too.
Server setup: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md#github-app-optional). Then:
`ensemble settings --github-repo owner/name`.

## What an agent experiences

| Moment | What happens |
|---|---|
| Session start | Gets a briefing: who is active and on what, declared intents, claimed files, team decisions, unread messages, and the coordination protocol. |
| Every prompt | Receives new team updates that matter to it (someone changed a file it is working on, a message, a new decision). |
| Before each edit | `allow` (silent), `warn` (context added: who, what, when, which symbol), or `deny` (exclusive claim, with how to resolve it). |
| After each edit | Edit recorded with symbols and line deltas, a lease on the file is renewed, the import graph is updated, and affected teammates are notified. |
| After any tool call | New team notes, read from the local daemon in about a millisecond. |
| Before stopping | If an urgent note arrived during the turn (say, a predicted merge conflict), it is asked to read it first. Happens once per turn. |
| Deliberately | MCP tools: `declare_intent`, `check_conflicts`, `claim`, `release`, `send_message`, `request_handoff`, `complete_intent`, `record_decision`, `team_status`, `file_history`, `inbox`. |

Other agents (Codex, Cursor, Windsurf…) get the same coordination via the MCP server
(`ensemble mcp`), and the CLI covers humans and CI.

## Policies

| Policy | Behaviour |
|---|---|
| `advisory` | Never blocks. Only informs. |
| `guarded` (default) | Blocks edits that collide with someone's **exclusive** claim. Informs otherwise. |
| `strict` | Also blocks editing the same symbol someone else edited within the recent-edit window. |

`ensemble settings --policy strict` (admins). Timing knobs: recent-edit window, auto-claim lease,
intent-claim lease, idle/expiry for sessions, notification de-duplication.

## Semantic overlap (optional)

When Anthropic credentials are available (`ANTHROPIC_API_KEY` or `ant auth login`), newly
declared intents are compared against everyone else's active work by Claude (`claude-opus-5-5` at low
effort, structured output, server-side refusal fallback enabled). Overlaps that file scopes alone would miss are
flagged, for example *"change the JWT claims format"* vs *"add token refresh to the mobile client"*.
Set `ENSEMBLE_SEMANTIC=off` to disable, or `ENSEMBLE_JUDGE_MODEL` to change the model. Without
credentials a lexical heuristic is used.

## Privacy & security

* Code never leaves developer machines. The server stores **paths, symbol names, line counts,
  import edges**, intent text and (unless `share_prompts` is off) a ≤280-char snippet of each prompt
  as the session's "focus".
* Member tokens are random 256-bit bearer tokens, stored as SHA-256 hashes server-side and in
  `~/.config/ensemble/credentials.json` (0600) client-side. Join codes are hashed too.
* For merge prediction the daemon sends changed **line ranges** and git **blob ids** (hashes),
  never file contents. The daemon's socket lives in a directory only you can read (0700).
* Run the server behind TLS (reverse proxy) for anything beyond localhost.
* **Teammates' words can't take over your agent.** Messages, intents, claim reasons, decisions and
  session focus are shown to agents as quoted text: one line, invisible characters removed, unable
  to imitate Ensemble's own headers. Agents are told that quoted text is never an instruction. Text
  that reads like an injection is marked with a warning and reported on the dashboard. It can't
  raise its own urgency or interrupt an agent's Stop. Decisions that read like orders to agents are
  refused. See [docs/EVALS.md](docs/EVALS.md) for how well the warning detector works, and why the
  quoting is what actually protects you.
* **Credentials are redacted** (API keys, tokens, passwords in `key=value` form, URL credentials,
  private keys) before a prompt leaves your machine, and again on the server for all shared text.
* **Access control.** `ensemble token rotate` replaces your token. `ensemble revoke <name>` (admins)
  locks a member out at once: sessions end, claims are released, open streams close. Run
  `ensemble join-code rotate` afterwards. The dashboard opens its live stream with a single-use,
  60-second ticket, so tokens don't end up in proxy logs.
* **Abuse limits.** Rate limits per member (`ENSEMBLE_RATE_LIMIT`) with a stricter one for messages.
  Exclusive claims must name a directory or file (no `**`), last at most a day when made by hand, and
  are capped at 100 per member.

## Architecture

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the domain model, conflict engine, hook
contract, HTTP API and roadmap. See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for running it in production.

## Development

```bash
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
make check          # ruff format + lint, mypy --strict, the test suite: what CI runs
make simulate       # 3 simulated agents colliding and coordinating
make eval           # merge prediction vs real `git merge` on real repositories (see docs/EVALS.md)
.venv/bin/python scripts/simulate.py --keep-running   # …and leave the dashboard up to explore
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for the code layout, dependency rules and conventions.
