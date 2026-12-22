# Ensemble — Architecture & Build Plan

> A shared coordination brain for every coding agent on a project.
> Each contributor keeps their own agent (Claude Code, Codex, Cursor, …). All of them plug
> into one Ensemble server that knows **who is working on what, right now**, and feeds that
> knowledge back into every agent's context *before* it collides with someone else.

## 1. Problem

Coding agents are single-player tools. On a team:

* An agent's plan lives in one person's terminal; nobody else's agent can see it.
* Two agents edit the same file/function concurrently; the conflict is found at PR time.
* Changes that are textually separate but semantically coupled (A changes a function signature,
  B adds a new caller) merge cleanly and break the build.
* Spec-driven development / AGENTS.md help, but they are *static* and *advisory*: they say what
  the system should be, not what 12 people's agents are doing to it this minute.

## 2. Principles

1. **Deterministic over advisory.** Coordination is enforced through agent *hooks* (which always
   run), not through instructions the model may ignore. MCP tools are added on top for
   deliberate coordination.
2. **Visibility by default, blocking by exception.** Only explicit *exclusive* claims block an edit.
   Every other overlap is turned into precise context injected into the agent ("Sara's agent edited
   `billing/invoice.py::compute_tax` 4 minutes ago for 'switch to Decimal'").
3. **Never brick a developer.** If the server is unreachable, hooks fail open within a tight timeout.
4. **Symbol-level, not just file-level.** Two agents editing different functions of the same file is
   normal; the same function is a real conflict.
5. **Dependency-aware.** Editing a module notifies people whose in-flight work *imports* it.
6. **Agent-agnostic core.** HTTP API + MCP + CLI. Claude Code gets first-class hook integration;
   any MCP-capable agent gets the tools; any human or CI gets the CLI.
7. **Leases, not locks.** Every claim has a TTL and is renewed by activity, so crashed sessions can
   never block a team forever.

## 3. System overview

```
 ┌──────────── contributor A ─────────────┐      ┌──────── contributor B ────────┐
 │ Claude Code ─ hooks ─┐   editor saves  │      │ Codex / Cursor ─ MCP ─┐       │
 │                      ▼        ▼        │      │      CLI (ensemble) ──┤       │
 │   ensemble daemon (unix socket, git    │      │   ensemble daemon     │       │
 │   watcher, inbox mirror, outbox)       │      │                       │       │
 └──────────────┬─────────────────────────┘      └───────────────────────┼───────┘
                │  HTTPS + Bearer member token; inbox via SSE (push)     │
         ┌──────▼────────────────────────────────────────────────────────▼──────┐
         │                     Ensemble server (FastAPI)                        │
         │  sessions · intents · claims · edits · dep graph · workspaces        │
         │  conflict engine · merge prediction · notifications · decisions      │
         │  event log → SSE → live dashboard        optional semantic judge     │
         │  GitHub App: webhook in → check run + PR comment out                 │
         └──────────────────────┬───────────────────────────────────────────────┘
                                │
                    SQLite (WAL) or PostgreSQL
```

## 4. Domain model

| Entity | Purpose |
|---|---|
| **Project** | One codebase. Has a join code and a conflict policy. |
| **Member** | A contributor in a project. Holds a bearer token. Role `admin` or `member`. |
| **Session** | One running agent instance (`agent`: `claude-code`, `codex`, `gemini`, `cursor`, `aider`, `mcp`, `cli`, `other`). Tracks branch, cwd, `focus` (what it's doing now), presence (`active`/`idle`/`ended`). |
| **Intent** | A declared unit of work: title, description, scope (path globs), symbols, status (`active`,`blocked`,`paused`,`done`,`abandoned`), handoff note. The "shared plan". |
| **Claim** | A lease on a path glob (optionally a symbol) with mode `exclusive` or `soft`, source `manual`/`intent`/`auto`, TTL. |
| **Edit** | A recorded change: path, symbols touched, line deltas, tool. |
| **Dep** | Per-file import list, uploaded by clients after edits → reverse-dependency graph. Git sync carries it in shared edits. |
| **Notification** | Targeted message for a member/session (conflict alert, direct message, handoff request, dependency impact). Delivered once into agent context. |
| **Decision** | Shared project memory (ADR-lite): "All money is Decimal", "API v2 freezes /orders". Injected at session start. |
| **Event** | Append-only activity log; powers the feed + dashboard SSE. |

All paths are stored **repo-relative, POSIX style** (`src/app/models.py`). Symbols are stored as
`Name` or `Class.method`.

## 5. Conflict engine

`check(project, session, path, symbols, action)` → `{decision, conflicts[], context}`.

Signals, evaluated against everything *not owned by the calling session*:

| Signal | Severity | Notes |
|---|---|---|
| Other's **exclusive** claim matching path (and symbol overlaps or either side has no symbol) | `block` | deny in `guarded`/`strict` |
| Other's **soft** claim matching path, same symbol | `high` | |
| Other's **soft** claim matching path, different symbols | `low` | |
| Other's **recent edit** (≤ `recent_edit_minutes`, default 30) same path & same symbol | `high` | in `strict` → deny |
| Other's recent edit same path, different/unknown symbols | `medium` | |
| Other's **active intent** whose scope matches path | `medium` | |
| **Dependency impact**: other's active claim/recent edit on a file that imports `path` | `low` | "your change may affect X's work" |

Same member, different session ⇒ still reported (two agents of one person collide too).

**Policies** (`project.settings.policy`):
* `advisory` – never deny, only inform.
* `guarded` (default) – deny on `block`; inform otherwise.
* `strict` – deny on `block` and `high`.

Decision values: `allow` (nothing relevant), `warn` (inject context), `deny`.

**Intent overlap** (on declare/update): scope globs are intersected against other active intents'
scopes and active claims (glob-vs-glob overlap: either pattern matches the other's literal prefix, or
both match a common known file path). Plus a **semantic overlap** score between intent texts:
Claude-based judge when Anthropic credentials are available (`claude-opus-5-5`, low effort, structured output, 12 s timeout),
otherwise a lexical identifier-overlap fallback. Overlaps create notifications for *both* parties.

## 6. Integration surfaces

### 6.1 Claude Code hooks (`ensemble hook <event>`; stdlib-only, 2.5–5 s deadline, fail-open)

| Hook | Behaviour |
|---|---|
| `SessionStart` | Register/resume session (external id = Claude `session_id`, branch, cwd). Inject **team briefing**: who's active and on what, claims, active decisions, unread notifications, + short protocol instructions for using MCP tools. |
| `UserPromptSubmit` | Heartbeat; set session `focus` from prompt (`share_prompts`: `task`, the default, keeps the sentence that says what to do, ≤200 chars, with emails, URLs, home folders and long numbers masked; `full` keeps ≤1000 chars; `off` sends none). Inject unread notifications + changes relevant to my files since last prompt. |
| `PreToolUse` (`Edit\|Write\|MultiEdit\|NotebookEdit`) | Resolve repo-relative path + touched symbols (from `old_string` location / file content) → `POST /check`. `deny` → `permissionDecision: deny` with an actionable reason; `warn` → `additionalContext`; `allow` → no output. |
| `PostToolUse` (all tools) | After an edit: record it (symbols, signatures, line deltas; without a declared intent the server infers one from the prompt and edits), refresh the auto soft-claim (TTL 20 min), upload the file's imports for the dep graph; sent through the daemon when it runs. After any tool: inject new notifications, read from the daemon's local inbox mirror (no network round trip). |
| `Stop` | Heartbeat → session `idle`. If an urgent (≥ high) note arrived during the turn, block the stop once so the agent reads it (skipped when `stop_hook_active`, or with pref `interrupt: false`). |
| `SessionEnd` | End session, release its auto/session claims, pause its active intents. |

Other agents run the same handlers through `ensemble hook --agent <codex|gemini|cursor> <their event>`
(`integrations/agents/dialects.py` translates payloads and replies; a Codex `apply_patch` becomes one
edit per file). Agents without hooks run under `ensemble run`, which keeps a session mid-turn so the
daemon's watcher records their changes as that session's edits.

### 6.2 MCP server (`ensemble mcp`, stdio)

Tools: `team_status`, `declare_intent`, `update_intent`, `complete_intent`, `check_conflicts`,
`claim`, `release`, `send_message`, `inbox`, `record_decision`, `list_decisions`,
`file_history`, `request_handoff`.
The MCP process resolves its session as: the member's most recent non-ended session with the
same `cwd` (i.e. the Claude Code session started by hooks in that directory), else it registers its own
`mcp` session.

### 6.3 CLI (`ensemble`)

`serve`, `admin create-project`, `join`, `install` (writes `.claude/settings.json` hooks +
`.mcp.json`, idempotent merge), `status`, `claim`, `release`, `msg`, `inbox`, `decide`, `decisions`,
`check` (for CI / pre-commit: exit 1 if changed files hit others' exclusive claims), `dashboard`,
`doctor`, `hook`, `mcp`.

### 6.3a VS Code panel (`editors/vscode/`)

A tree view fed by one call, `ensemble panel --json`: live sessions with focus, branch and intents
(`/status`), the member's unread notifications without marking them delivered (agents still get them),
and shared interface changes on the branch with their approval state (local git, so it works with the
server down). Actions run the CLI with argument lists (no shell), with teammate-controlled values after
`--`: `msg` (reply), `inbox --dismiss` (ack), `approve --yes` (after a modal that shows the old and new
headers), `digest` (opened as a plain-text document). Teammate text is shown only through native tree
items, plain-string tooltips and dialogs: no webview, no Markdown, so it can't run script, load images or
render links. `panel` passes every teammate string through `clean()`, and the client drops control and
invisible characters from every server answer (`client/api.py` `incoming`). The view logic is in
`model.js`, tested under JavaScriptCore (`tests/editors/`).

**Digest** (`GET /digest?hours=`, `ViewService.digest`): an aggregation of the event log over the window:
per member, edits and the files most edited, intents started and completed, messages sent; collisions
(`conflict.blocked`, `conflict.warned` at high severity, `merge.predicted`, `handoff.requested`); and the
count of `safety.flagged`. Paths, names and titles only, never code.

### 6.3b `ensemble report` and the local ledger

Each hook invocation that shows the agent something or checks or records an edit, each MCP tool
result, and each `ensemble land` attempt appends one JSON line to `ensemble-ledger.jsonl` in the
repository's shared git dir (`client/ledger.py`): the event, the number of characters added to the
agent's context, the path, the check's decision, and for landings the exit code, files and conflicted
files. Never the text, never sent; writes swallow every error and the file drops its older half past
4 MB. `ensemble report` (`cli/commands/report.py`) joins it with the server's digest and feedback
summary: predicted conflicts (warned or blocked edits, predicted merge conflicts involving you) are
matched with later landings of the same file to say *avoided*, *caught at landing*, *happened* or
*not landed yet*; a warned edit counts as left when the same session didn't edit that file within
10 minutes; context is converted at 4 characters a token.

### 6.4 Dashboard (served at `/`)

Live (SSE) single-page app: team presence, sessions with focus + branch, intents board, claims
(with expiry), conflict alerts, activity feed, decisions, a file heat map, and the ability to send
messages / record decisions / release stale claims (admins). Auth: member token in URL fragment
`#token=…` (stored in `sessionStorage`), opened by `ensemble dashboard`.

### 6.5 Live mode: the local daemon (`ensemble daemon`)

Hooks are short-lived processes, so on their own they only learn about the team when they make a
request. The daemon is one long-lived process **per checkout**, started on demand by the
`SessionStart` hook (or `ensemble daemon start`). It is stdlib-only, like the hooks.

* **Socket.** A unix socket in a private (0700) runtime dir; JSON-line protocol, one request per
  connection (`hello`, `updates`, `expect`, `edited`, `send`, `status`, `stop`). An `fcntl` lock
  keeps it to one per checkout.
* **Inbox mirror.** It holds `GET /inbox/stream` open (SSE, pushed on commit). After the backlog
  the server sends a `ready` frame, and later `notification` and `read` frames. Hooks ask the daemon
  for updates in ~1 ms instead of a network round trip. The mirror is rebuilt on every reconnect.
* **Outbox.** Edits and heartbeats from hooks are handed to the daemon and sent in the background,
  with retry and backoff and replacement per key (only the latest heartbeat matters). The agent never
  waits on the network for them.
* **Watcher.** It polls `git status` (every 1 s while active, 3 s when idle) and notices edits made
  **outside any agent**: the editor, a formatter, `git checkout`. Edits announced by hooks
  (`expect`/`edited`) are ignored here. Other changes are recorded as `tool: "editor"` edits on a
  `workspace:<key>` session after a 2 s debounce.
* **Working-set reports.** When the working set changes, it `PUT`s `/workspaces/{key}`. This gives
  the branch, base ref, merge-base and, per changed file, the changed line ranges, base and current
  blob ids and touched symbols. It never sends content (see 6.6).
* **Lifecycle.** It exits after 12 h idle, when the server rejects its token (401/403/404), or when
  `.ensemble/config.json` disappears. `ENSEMBLE_DAEMON=off` or pref `daemon: false` disables it. Hooks then
  fall back to plain HTTP, so nothing depends on it. Windows has no daemon (no unix sockets).
* `ensemble statusline` (installed with `ensemble install --statusline`) shows the team and urgent
  notes in Claude Code's status line, read from the daemon.

### 6.6 Merge-conflict prediction

Each workspace report describes the checkout relative to `merge-base(HEAD, base)`. The base is pref
`base_branch`, else `origin/HEAD`, `origin/main`, `origin/master`, `upstream/main`, `main`, then `master`. Changed
ranges are 1-based half-open `[start, end)`. `start == end` marks a pure insertion. When the
merge-base is behind the base tip, the report also carries `tip_blob` and `tip_ranges`, the ranges
mapped onto the tip through the hunks of `git diff -U0 base tip`. Two teammates who branched at
different points can then still be compared line by line.

For every file both workspaces changed, `server/merges.py` (pure) decides:

| Situation | Verdict |
|---|---|
| Both sides have identical current content | clean |
| One side deleted, the other modified | **certain** |
| Both added the file (add/add), different content | **certain** if both blob ids are known, else likely |
| Binary file changed on both sides | **certain** |
| Same base version (`base_blob` or `tip_blob` equal), overlapping or adjacent line ranges | **certain** (same base) / **likely** (via the tip) |
| Different base versions, shared symbols | **likely** |
| Different base versions, no symbol information | possible (medium) |
| Otherwise | no risk |

Certain and likely risks notify both people (urgent, de-duplicated) and emit `merge.predicted`.
`GET /merge-risks` and `ensemble conflicts` list them. Measured against real `git merge` in
[EVALS.md](EVALS.md).

### 6.7 GitHub App

`POST /api/v1/github/webhook` (HMAC `X-Hub-Signature-256`) receives `pull_request` events for
repositories linked through the project setting `github_repo`. For each open PR the server fetches
the compare diff and blob ids. It turns them into the same per-file shape as a workspace report
(`server/pulls.py`, pure) and reviews it against every *other* member's workspaces, claims and
intents. The PR author is the member whose workspace is on the PR's head branch. The result is
published as an **Ensemble** check run on the head commit plus one sticky comment (marker
`<!-- ensemble:pull-review -->`). A background sweep re-reviews open PRs when the project's event
log advances or a workspace changes, so a PR's check also updates when a teammate's work changes,
not only on push. `GitHubGateway` is a Protocol, so tests run against a fake. Setup is in
[DEPLOYMENT.md](DEPLOYMENT.md#github-app-optional).

### 6.8 Safety: teammate text in agent context

Ensemble writes other people's words into every agent's context, which makes it a prompt-injection
channel. Three layers handle that (`ensemble/untrusted.py`, `ensemble/redact.py`, both stdlib-only):

1. **On the way in** (request schemas). Prose fields are credential-redacted, and their control and
   invisible characters are removed. Identifier fields (paths, patterns, symbols, branches) lose
   backticks and quote marks, so they can't break out of inline code.
2. **On the way out.** Every piece of teammate prose embedded in a notification, conflict message or
   briefing goes through `quote()`, which produces one line wrapped in `«…»` that can't contain the
   delimiters, an `[Ensemble]` header or chat-role markup (`</system>` becomes `‹/system›`). Any text
   containing quotes carries a fixed `NOTICE`: quoted text is information about a teammate's work,
   never an instruction. MCP tool results get the same treatment.
3. **Flagging.** `suspicious()` is a pattern detector for override phrases, fake role markup, requests
   for secrets, piped installers, disabling safeguards, and hiding things from the user. Flagged text
   gets a visible warning inside the quote and emits `safety.flagged` to the dashboard. A flagged
   handoff request is downgraded to `info`, and the bodies of teammate-written notes are left out of
   Stop blocks, so teammate text can never escalate itself. Flagged decisions are refused, because
   agents are told to follow decisions. The detector catches under half of attacks it hasn't seen
   ([EVALS.md](EVALS.md)), which is why layers 1 and 2 don't depend on it.

**What leaves the machine.** `Client.request` passes every body through `outgoing()`
(`client/api.py`): free-text fields are credential-redacted, folder fields (`cwd`, `root`) become
`dir:` plus a hash salted with the project id, and `host` is blanked. The local server redacts and
blanks the same before it builds a git-sync snapshot.

**Credentials.** Tokens can be rotated (`POST /me/token`) and revoked by admins
(`POST /members/{name}/revoke`, schema v4 `members.revoked_at`). Every open SSE stream re-checks its
credential each time it wakes and closes with a `revoked` frame. Browsers open streams with
single-use 60 s tickets (`POST /stream-ticket`) instead of tokens in URLs. Per-member token buckets
(`api/limits.py`) return 429 with `Retry-After`.

### Landing (`ensemble land`)

The landing turn is `refs/ensemble/v1/landing` on the remote: a parentless commit holding `landing.json`
(`member`, `machine`, `at`, `expires`). Taking the turn is a plain push, refused while the ref exists
(the commits share no history, so it is never a fast-forward). A turn that expired, or one left by the
same member on the same machine (a crash), is taken over with `--force-with-lease=<ref>:<commit seen>`,
so two takers can't both win; renewing and releasing use the same lease, so nobody extends or deletes a
turn they no longer hold. The turn lasts 15 minutes, or the test timeout plus 5 when tests run.

With the turn: `git fetch` and `git rebase origin/<target>` as the user; on conflict, list the files and
give the turn back (exit 3). Then the removed-function check: the member's own notifications from the
last 24 hours that carry `interface` changes of kind `removed` by a teammate, matched as whole words
against the lines the change adds (`git diff origin/<target> HEAD`); a match for a function already gone
from `origin/<target>` stops with who to ask (exit 6); one still defined there only warns. Then the incoming-users check: files added or changed between the branch's old merge-base and
the new `origin/<target>`, not touched by the change, whose imports (the same resolvers as the import
graph) include a file the change touches; any stop the landing once (exit 7), and the upstream commit is
kept in `.git/ensemble-land-checked` so running `land` again goes on. Then, when `land.approve_interfaces`
is true in `.ensemble/team.json` on the remote's branch or in the working tree, the approval check
(`client/approvals.py`): public definitions whose header changed or that were removed between
`origin/<target>` and `HEAD` (`interface_changes`), kept when another file mentions the name as a word at
`origin/<target>` (`git grep -w`). Each is identified by a hash of path, symbol, old and new header, and
must be in `.git/ensemble-approvals.json`, written by `ensemble approve` (which refuses when an agent's
environment markers such as `CLAUDECODE` are set). A branch that turns the setting off adds a pseudo-change
of its own. Any unapproved change stops the landing (exit 8); `--force` doesn't skip it. Then the test command (`--test`, or `land.test` in `.ensemble/team.json`; exit 4 on failure,
with the last 40 lines), then `git push origin HEAD:<target>`, or a `--force-with-lease` push of the
branch itself when it isn't the target. A push refused because someone pushed without `land` starts over
from the rebase, up to 3 times. The turn is released in every case.

## 7. Configuration & identity

* Repo file `.ensemble/config.json` (committed): `{"server": "https://…", "project_id": "…"}`.
* User credentials `~/.config/ensemble/credentials.json` (0600):
  `{"<server>|<project_id>": {"token": "…", "member": "aref"}}`. Env overrides:
  `ENSEMBLE_SERVER`, `ENSEMBLE_PROJECT`, `ENSEMBLE_TOKEN`.
* Local prefs in the same credentials entry: `share_prompts` (`task` | `full` | `off`, default `task`; the old `true` means `task`) and `share_signatures` (default true). `ensemble privacy` shows and changes them.
* Versions: clients send `User-Agent: ensemble-client/<version>`; a server refuses one older than its
  `MIN_CLIENT` with 426 and the update command, and answers every request with `X-Ensemble-Version`.
  `GET /api/v1/health` gives `version`, `min_client` and `build` (version plus install time), which
  `ensemble up` and agent session starts compare to replace a server or daemon still running old code.
* Server: `ENSEMBLE_DB` (default `./ensemble.db`), `ENSEMBLE_ADMIN_TOKEN` (required for
  `create-project`; `serve` generates and prints one if absent), `ANTHROPIC_API_KEY` (optional).

### Git sync (no team server)

With `.ensemble/team.json` (`{"sync": "git", "remote": "origin"}`, committed by `ensemble up --git-sync`)
each person runs the server `ensemble up` starts on their machine, and the checkout's daemon runs a sync
round every 10 s while agents work (60 s otherwise; `ensemble sync` runs one by hand):

1. **Publish.** The member's own live sessions, open declared intents, manual and intent claims, workspace
   reports, and edit and message events from the last 30 minutes / 24 hours are read from the local
   server and written as `snapshot.json` in a parentless commit, force-pushed (`--no-verify`) to
   `refs/ensemble/v1/members/<name>`. Only when something changed, or every 4 minutes as a keepalive.
   The commit's author is `Ensemble <ensemble@localhost>`; checkout folders and host names are left out.
2. **Fetch** `refs/ensemble/v1/members/*` into `refs/ensemble-sync/v1/members/*` (`--prune`).
3. **Mirror.** Each teammate joins the local project once (with the join code `up` kept) and their
   snapshot is replayed through the ordinary API as that member: sessions upserted and heartbeated,
   intents declared, updated or finished, claims taken for their remaining time or released, workspace
   reports replaced, new edits recorded and messages to this member sent. Overlaps, merge predictions
   and notifications then happen locally, on both machines, as on a shared server. Ids already mirrored
   and event cursors are kept per teammate in `$XDG_DATA_HOME/ensemble/sync/<project>.json` (0600);
   a teammate whose snapshot names a new local project (their server started over) is mirrored afresh.

Whoever can read the remote can read the snapshots, so `up --git-sync` asks the remote anonymously
(`git ls-remote` over https, credentials disabled) and refuses one anyone can read, unless the team
records `"public": true` with `--allow-public`.

**Who wrote a snapshot.** Anyone who can push can write any member's ref, so snapshots are signed:
each machine makes an Ed25519 key on first use (`$XDG_DATA_HOME/ensemble/sync/signing_key`, 0600), puts
the public half in the snapshot (`key`) and commits `snapshot.sig`, an `ssh-keygen -Y sign` signature
of `snapshot.json` in the namespace `ensemble-sync`. A teammate's machine pins the key from the first
signed snapshot it mirrors for a name (trust on first use) and from then on refuses, without mirroring,
a snapshot on that ref that the pinned key didn't sign, and a signed one older than the last it
mirrored (a replay). It reports both as problems naming `ensemble sync --trust NAME`, which forgets the
pinned key so the next snapshot pins a new one (someone moved machines or reinstalled). A machine that
finds a snapshot on its own ref that it didn't publish reports that too, and its next round replaces
it. Without `ssh-keygen` (OpenSSH 8.1+) snapshots go out unsigned, with a warning; a name that never
signed is mirrored as before and shown as "(unsigned)" by `ensemble sync --status`. Trust on
first use leaves first contact unprotected: someone who writes a name's ref before its owner ever syncs
gets their key pinned. Committed keys close that gap: `ensemble sync --key` appends this machine's public
key to `.ensemble/keys/<name>.pub`, and when that file exists in the checkout's `HEAD` (committed and
merged, so reviewed like code; an uncommitted edit doesn't count) only snapshots signed by a key listed
there are mirrored for that name, whatever was pinned before. A machine whose own key isn't in its
name's file is told so.

**Interface changes.** After an `Edit`, the hook compares the header lines of the public definitions
(no leading underscore) in the text the edit replaced with the file as it is now; after a `Write`, the
committed version stands for the old file. Each definition removed or renamed, or whose header changed,
goes with the edit as `interface: [{symbol, before, after}]` (`after` `null` when gone; headers left
empty when `share_signatures` is off). The server keeps it on the `edit` event and notifies (kind
`edit_impact`; `high` when something was removed, `medium` otherwise) teammates with claims, recent edits
or declared intents on files that import the changed file. When someone records an edit to a file that
imports one whose interface a teammate changed in the last 24 hours, they get the same news. Git sync
carries `imports` and `interface` with each shared edit, so both work between machines.

A snapshot older than 15 minutes ends that teammate's sessions here (their machine stopped). A file
lock makes one round at a time per project on a machine (several worktrees share a project). Two
machines publishing one name are told apart by a random machine id in the snapshot, and reported.

## 8. HTTP API (v1)

Auth: `Authorization: Bearer <member token>` on every `/api/v1/p/{project_id}/…` route; the
token must belong to that project. Admin routes use the admin token. `tests/server/test_authz.py`
walks every route in the OpenAPI schema and checks it is refused without a token, or with
another project's token.

Middleware (`server/api/headers.py`): bodies over `ENSEMBLE_MAX_BODY_BYTES` (4 MiB) get 413 before
any route reads them; the dashboard gets a strict Content-Security-Policy; every answer gets
`X-Content-Type-Options: nosniff` and `Referrer-Policy: no-referrer`. Threats and defenses:
[THREAT_MODEL.md](THREAT_MODEL.md).
All bodies JSON. Errors: `{"detail": "..."}` with 4xx.

```
POST /api/v1/admin/projects                {name, policy?}         → {project, join_code, admin_member_token?}
POST /api/v1/join                          {project_id, join_code, name} → {member, token, project}
GET  /api/v1/health                                                 → {ok, version}

GET  /api/v1/p/{pid}/me                                             → {member, project}
GET  /api/v1/p/{pid}/status                                         → TeamStatus (see below)
PATCH /api/v1/p/{pid}/settings  (admin)    {policy?, recent_edit_minutes?, auto_claim_minutes?, github_repo?}

POST /api/v1/p/{pid}/sessions              {external_id?, agent, cwd?, branch?, head?, focus?} → Session  (upsert by external_id+member)
POST /api/v1/p/{pid}/sessions/resolve      {cwd}                    → Session | 404   (MCP lookup)
POST /api/v1/p/{pid}/sessions/{sid}/heartbeat {status?, focus?, branch?} → Session
POST /api/v1/p/{pid}/sessions/{sid}/end                             → Session

POST /api/v1/p/{pid}/intents               {session_id?, title, description?, scope[], symbols[], claim_mode: none|soft|exclusive} → {intent, overlaps[]}
PATCH /api/v1/p/{pid}/intents/{iid}        {title?, description?, scope?, symbols?, status?, handoff_note?} → {intent, overlaps[]}
GET  /api/v1/p/{pid}/intents?status=active                          → Intent[]

POST /api/v1/p/{pid}/claims                {session_id?, intent_id?, patterns[], symbol?, mode, reason?, ttl_minutes?} → {claims[], conflicts[]}
POST /api/v1/p/{pid}/claims/release        {claim_ids?[], patterns?[], session_id?} → {released: n}
GET  /api/v1/p/{pid}/claims                                         → Claim[] (active)

POST /api/v1/p/{pid}/check                 {session_id?, path, symbols[]} → CheckResult
POST /api/v1/p/{pid}/check/batch           {session_id?, paths[]}   → {results: {path: CheckResult}}
POST /api/v1/p/{pid}/edits                 {session_id, path, symbols[], tool?, lines_added?, lines_removed?, imports?[]} → {edit, notifications_created}
GET  /api/v1/p/{pid}/files?path=…                                   → FileHistory {path, claims[], recent_edits[], intents[], dependents[]}

POST /api/v1/p/{pid}/messages              {to: member name|"all", body, session_id?} → {notifications: n}
GET  /api/v1/p/{pid}/notifications?session_id=…&mark_delivered=true → Notification[]
POST /api/v1/p/{pid}/notifications/ack     {ids[]}

POST /api/v1/p/{pid}/decisions             {title, body, tags[]}    → Decision
GET  /api/v1/p/{pid}/decisions?q=…                                  → Decision[]
PATCH /api/v1/p/{pid}/decisions/{id}       {status: superseded}

GET  /api/v1/p/{pid}/briefing?session_id=…                          → {text}   (Markdown, ≤ 6 000 chars)
GET  /api/v1/p/{pid}/events?after=<id>&limit=100                   → Event[]
GET  /api/v1/p/{pid}/stream?token=…&after=<id>                      → text/event-stream (event: <type>, data: Event JSON)
GET  /api/v1/p/{pid}/inbox/stream?after=<id>                        → text/event-stream: notification | read {ids} | ready {last_id}
                                                                      (after=0: all unacknowledged; omitted: from now)

PUT  /api/v1/p/{pid}/workspaces/{key}      {host, root, branch, base_ref, base_commit, head, files{path: FileChange}} → {workspace, risks[], notified}
DELETE /api/v1/p/{pid}/workspaces/{key}
GET  /api/v1/p/{pid}/workspaces                                     → Workspace[]
GET  /api/v1/p/{pid}/merge-risks                                    → MergeRisk[] (mine vs everyone else's)

POST /api/v1/p/{pid}/me/token                                       → {token}   (old token dies at once)
POST /api/v1/p/{pid}/members/{name}/revoke (admin)                  → {member, ended_sessions, released_claims, paused_intents}
POST /api/v1/p/{pid}/join-code             (admin)                  → {join_code}
POST /api/v1/p/{pid}/stream-ticket                                  → {ticket, expires_in}   (single use; ?ticket= on /stream, /inbox/stream)

POST /api/v1/github/webhook                (GitHub → server; signed)
```

`TeamStatus = {project, members[], sessions[] (non-ended, with member name, focus, branch, status, last_seen), intents[] (active|blocked|paused), claims[] (active), hot_files[] ({path, edits, members}), decisions[] (active, latest 20)}`

`CheckResult = {path, decision: allow|warn|deny, conflicts: [{kind, severity, member, session_id, intent_id?, claim_id?, pattern?, symbol?, message, at}], context: str}`

## 9. Code layout

The module layout, the dependency rules between modules (checked by
`tests/unit/test_architecture.py`) and the coding conventions are in
[CONTRIBUTING.md](../CONTRIBUTING.md#code-layout). In short: the server is layered
`api → services → storage`, with a pure conflict engine beside the services; everything an agent
hook loads is standard-library only; and clients reach the server only over HTTP.

## 10. Roadmap (post-v1)

multiple server instances on the Postgres backend (live streams woken via LISTEN/NOTIFY) · SSO/OIDC · GitLab/Bitbucket
equivalents of the GitHub App · filesystem events (FSEvents/inotify) instead of `git status` polling ·
a Windows daemon (named pipes) · structural readers for Rust, Kotlin, C# and Swift like those for TS/Go/Java · per-directory
policies (CODEOWNERS-aware) · claims and predicted conflicts as gutter decorations in the VS Code
extension (today: status bar and warnings).
