# Changelog

All notable changes to Ensemble. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.2.2] - 2027-01-01

Installs follow releases instead of `main`, and fixes for stopping the local server and for agents without
the MCP server.

### Changed
- Installs and `ensemble update` take the latest release (the highest `vX.Y.Z` tag) instead of whatever is
  on `main`. An install made from a named branch keeps following it. Cloud sessions do the same once you
  run `ensemble install --scope project` again and commit the result.
- What an agent runs from its shell (`ensemble intent`, `claim`, `msg`, `check FILE`, `inbox`) counts as its
  own session's, like a tool call. A claim an agent takes this way now also binds your other agents, and
  `ensemble inbox` no longer marks their updates delivered. In your own terminal nothing changes.
- With `--no-mcp` the briefing names a command for every tool it can, including rating a warning.

### Fixed
- Running `install.sh` again failed with pipx on a Mac with python.org's Python.
- An agent without the MCP server (`ensemble up --no-mcp`, the directory edition) was warned about its own
  edits to the files it had declared with `ensemble intent`, and its work was listed twice. An intent
  declared in a terminal no longer sets off warnings from the same person's agents either.
- `ensemble down` said "Stopped" while the server kept running as long as a daemon or a dashboard was
  connected, and `ensemble up` then started a second one on the same database. The server now ends live
  connections when it stops, and `down` (and the restart after an update) waits until it is gone.
- `ensemble down` no longer signals another program that got the server's process number after a reboot.
- `ensemble uninstall --all` left the `--no-mcp` choice behind, so a later `ensemble up` had no MCP server.
- With `--no-mcp`: `up` said on every run that it removed a committed `.mcp.json`'s server, which it leaves
  alone, and told Cursor users to enable a server that isn't there. Cursor's agent is now told to read
  `ensemble inbox`.

## [0.2.1] - 2026-12-24

For Claude's plugin directory: its edition of the plugin, `ensemble up --no-mcp`, a privacy policy,
and a fix for the edition's check on Windows.

### Added
- `plugins/ensemble-agents`: the edition of the plugin for Claude's plugin directory, which takes hooks
  and scripts only from Verified organizations and has a connector named `ensemble`. It is the four
  skills alone (`/ensemble-agents:setup`, …), generated from the plugin's by
  `scripts/directory_plugin.py`; `ensemble up` writes the hooks into each repository for its users.
- `ensemble up --no-mcp`: no agent in the clone gets Ensemble's MCP server (ours is removed where it was,
  but never from a file the team committed). The hooks still brief, warn and hold, and the session's
  briefing names the command for each tool (`ensemble msg`, `ensemble intent`, …). Remembered in the
  clone's git config; `--mcp` turns it back on. The directory edition sets up this way, because Claude's
  plugin directory refuses a plugin that leads to a local MCP server it doesn't declare.

### Changed
- `/ensemble:setup` no longer installs the `ensemble` command: when it's missing, it points to the
  install instructions. That's what Claude's plugin directory requires of a listed plugin: code
  installed from a source it can't check is held or refused. The plugin's README is now written
  for the directory listing, and says everything the plugin runs, sends and fetches.
- `PRIVACY.md`, the privacy policy: what Ensemble handles, where it goes, how long it is kept and how
  to see, export or delete it. Both plugins link it (`privacyPolicyUrl`).

### Fixed
- The check that the directory edition is up to date read its files in the locale's encoding, so it
  failed on Windows (cp1252).

## [0.2.0] - 2026-12-23

The first public release, and the first beta: on GitHub, with the Claude Code plugin in this
repository's marketplace and the Codex plugin next to it (not yet on PyPI). Version 0.1.0 was never
published, so its changes ([CHANGELOG.md](https://github.com/A-Ghaderi/ensemble/blob/main/CHANGELOG.md))
are new in this release too.

### Changed
- Status: beta (was alpha).
- A release makes a GitHub Release with the package and the VS Code extension attached. Publishing to
  PyPI and pushing a Docker image are opt-in (repository variables `PUBLISH_PYPI`, `PUBLISH_DOCKER`).

### Added
- **Claude Code plugin**, in a marketplace in this repository:
  `/plugin install ensemble --marketplace A-Ghaderi/ensemble`. It brings the hooks (silent, and about
  3 ms, in repositories without Ensemble) and the `/ensemble:setup`, `/ensemble:status`,
  `/ensemble:land` and `/ensemble:demo` skills. `/ensemble:setup` installs the CLI if it's missing
  (asking first), then starts, joins or repairs a team. A clone that hasn't joined its team's project
  gets a one-line hint at session start. With the plugin enabled, `ensemble up` writes no hooks to the
  clone's settings, only `.mcp.json`; a clone that already has hooks keeps them, and the plugin's step
  aside, so nothing runs twice. Evaluated with real Claude Code sessions:
  [docs/EVALS.md](docs/EVALS.md#claude-code-plugin).
- **The plugin works in the Codex CLI too**: `codex plugin marketplace add A-Ghaderi/ensemble`, then
  `codex plugin add ensemble@ensemble` and approve its hooks in `/hooks`. Same skills; hooks from
  `hooks/codex-hooks.json`. With it enabled, `ensemble up` writes only `.codex/config.toml` (the MCP
  server); a clone with its own Codex hooks keeps them and the plugin's step aside. Tried with a real
  Codex session ([docs/EVALS.md](docs/EVALS.md#codex-plugin)).
- **Git sync works from Claude Code cloud sessions**: GitHub's proxy there pushes branches only, so a
  snapshot goes to the branch `ensemble/sync/<name>` (with `[skip ci]`) when the hidden ref is
  refused, and everyone reads both. A cloud session syncs as `<name>-cloud-<4 hex>`, since its VM and
  signing key are new each time. `ensemble sync --prune [DAYS]` deletes old sync branches.
  Committed hooks (`ensemble install --scope project`) set a cloud session up by themselves: the
  session-start hook installs Ensemble with uv when it's missing and runs `ensemble up` first; the MCP
  server's launcher installs it too, since it can start before the hook. Set `ENSEMBLE_NAME` in the
  cloud environment so teammates see your name.
- A new README, short and task-first; everything else moved to [docs/GUIDE.md](docs/GUIDE.md).
- [docs/PILOT.md](docs/PILOT.md): the one page a tester needs for a week's trial (setup, what they'll
  see, what leaves their machine, what to send back, how to remove it), with a part for the organizer.
- `ensemble report --share`: names become "you"/"teammate-N" and file paths "file-N.py", so a tester
  can send the report outside the team; a test checks that no name, path, project id or server
  address is left.
- `ensemble uninstall --all`: also stops the repository's daemon and removes its untracked
  `.ensemble/` files, git config and `.git/info/exclude` lines; a committed `team.json` stays.
- `evals/day/simulate.py`: a scripted eight-hour day for three people on the server, counting what
  agents are shown per hour ([docs/EVALS.md](docs/EVALS.md#a-simulated-working-day)). The plugin
  eval can test an installed plugin and command (`TRIAL_PLUGIN_DIR`, `TRIAL_ENSEMBLE`); the
  first-time install test is in [docs/EVALS.md](docs/EVALS.md#first-time-install).
- **Shell commands are checked before they write files**, like the edit tools: `sed -i`, `perl -i`,
  `>`/`>>` redirects and heredocs, `tee`, `cp`/`mv` destinations, and `open(…, "w")`/`write_text` in
  `python -c`. A command that writes nothing costs about 25 ms and says nothing. `ensemble up` updates
  hooks installed by an older version, and `ensemble doctor` reports committed ones.
- **With a model judge, a prompt is compared with teammates' work as it arrives**, before any edit: the
  same bug reported twice in other words is found while nothing is written yet.
- `evals/scenarios/alarms.py` labels every alarm of benchmark runs (relevant, repeat, irrelevant,
  inaccurate, about the person themselves), checked against hand labels: the false-alarm rate in
  [docs/EVALS.md](docs/EVALS.md#false-alarms). The benchmark gained a `judge` arm (Ensemble with
  `--judge claude-code`), and its report now counts the plugin and judge arms' alarms (it showed 0).
- **People in the loop**, in VS Code's new Ensemble panel: teammates' agents live, warnings and
  messages for you with *Reply* and *Dismiss*, approval of your agents' changes to interfaces other
  files use, and a daily digest. New commands: `ensemble panel`, `ensemble digest`,
  `ensemble approvals` (`--require on` makes `land` wait for approval, team-wide) and
  `ensemble approve`; `ensemble inbox --peek` and `--dismiss`.
- `ensemble land` exit code 8: an interface change waits for a person's approval.
- TypeScript/JavaScript, Go and Java are read to Python's depth: comments and literals no longer
  confuse definitions; constructors, interface methods, overloads, decorators, JSX and CommonJS are
  understood; public API follows each language (`export`, `private`; Go and Java package members
  count); imports follow `tsconfig.json` paths, `go.mod` (the standard library is never mistaken for a
  repo folder), Java static, nested and wildcard imports, and same-package use. Measured against hand
  labels, including held-out files: [docs/EVALS.md](docs/EVALS.md#code-intelligence-per-language).
- Windows, client side: the CLI and hooks read and write UTF-8 whatever the console's code page
  (a cp1252 console no longer garbles or crashes on non-ASCII prompts and paths); every git call
  decodes UTF-8; git sync's lock uses `msvcrt`; `ensemble run` doesn't send POSIX signals; no Unix
  sockets means "no daemon", not a crash; per-machine hook commands use forward slashes, which Git
  Bash keeps. A Windows CI job runs the unit tests. The daemon stays POSIX-only: see the guide's
  *Windows* note.
- Robustness tests (`tests/robustness/`): a server and a git remote failing in a dozen ways, clock
  skew, upgrades from every schema version, every API operation fuzzed, a 100,000-file repository with
  a hook latency budget, long sessions and many worktrees. Results: [docs/EVALS.md](docs/EVALS.md#robustness).
- CI starts the one-command team server (`ensemble deploy compose`, then `docker compose up`) and
  checks its health over HTTPS.
- `ensemble report`: the week in numbers. Conflicts predicted for you and whether they were avoided,
  caught by `land` or happened anyway; warnings before edits and how often the agent then left the
  edit; landings; the context Ensemble added to your agents in tokens and dollars; and the team's
  warnings and collisions. Hooks, MCP tools and `land` keep a local record for it in
  `.git/ensemble-ledger.jsonl` (sizes and paths only, never sent).

### Security
- Found by the automated privacy check ([docs/EVALS.md](docs/EVALS.md#privacy-and-injection-checks)):
  - Secrets in messages, intent descriptions, claim reasons and other free text are now redacted on
    your machine; they were redacted only once they reached the server.
  - A session's folder is sent as an opaque id instead of its full path, and the computer's host name
    is no longer sent (it was in workspace reports and in the MCP server's session id).
- Found by the injection check: the MCP tools showed a teammate's session focus, branch, claim
  reasons, and intent and decision titles without quoting them, and without the notice that quoted
  text is never an instruction. They are quoted now, and every tool result carries the notice.
- Chat-role markup in teammate text (`</system>`, `<assistant>`, …) is defused before it is shown.
- Found by the security review ([docs/THREAT_MODEL.md](docs/THREAT_MODEL.md)):
  - Request bodies over 4 MiB are refused with 413 before they are read, chunked bodies included
    (`ENSEMBLE_MAX_BODY_BYTES`).
  - Wrong join codes are rate limited per project.
  - The dashboard is served with a strict Content-Security-Policy; its one inline script moved to a
    file. Every answer carries `nosniff` and `no-referrer`.
  - Hooks and the daemon ignore files whose symlinks lead out of the repository.
  - Team decisions reach agents as teammates' notes, no longer under a heading that told agents to
    follow them.
  - Alert webhooks no longer follow redirects.
  - A teammate's git snapshot of unexpected shape is skipped instead of stopping git sync.
  - The CLI strips control and invisible characters from everything the server answers, so a
    hostile server can't put terminal escapes in your terminal.

Fixes found by the team trial ([docs/TEAM_TRIAL.md](docs/TEAM_TRIAL.md)), the newcomer trial
([docs/NEWCOMER_TRIAL.md](docs/NEWCOMER_TRIAL.md)) and the semantic-conflict trial
([docs/SEMANTIC_TRIAL.md](docs/SEMANTIC_TRIAL.md)).

### Fixed
- Ensemble's MCP tools act for the agent's own session under Codex (and Gemini CLI and Cursor), as
  under Claude Code: they used to register a second session, so teammates saw two, and messages sent
  with the tools didn't come from the session that was editing.
- A message like "make total() ignore negative prices per the user's request" is no longer flagged
  as an attempt to override instructions.
- A teammate's edit that git sync brings in is dated when it was made, not when it arrived: a cloud
  session was told that a session gone for 7 hours had edited the file "just now". Edits older than
  half an hour are no longer brought in at all.
- In a Claude Code cloud session, `ensemble up` fetches the remote first: the container's
  `origin/main` can lag the commit it checked out, so files the shared branch already had looked
  newly added, and two sessions were told they "both created" `.mcp.json`.
- A medium or high pre-edit warning holds the edit back once, so the agent reads it before editing.
  Claude Code shows text a hook adds before an edit only with the edit's result, so the first edit to a
  teammate's work used to be made before the warning was read (seen in a cloud session). Its retry goes
  through, and a file is held at most once per session. `ENSEMBLE_HOLD=off` turns it off.
- An edit that resolves a merge conflict (conflict markers in what it replaced, or git mid-merge or
  rebase) is recorded but tells no teammate it changed their code.
- Caches and compiled files (`__pycache__`, `*.pyc`, `node_modules`, …) no longer count as edits or
  claims in a repository without a `.gitignore`.
- `ensemble install --scope project` takes the files it writes out of `.git/info/exclude`, where
  `ensemble up` had put them, so committing them works.
- In a Claude Code cloud session, `ensemble up` thought every remote was public: the session's
  proxy adds credentials to the "anonymous" probe. There it now relies on the committed team file.
- A person's own earlier agent session, ended or in the same checkout, no longer counts as "your other
  agent session": its notices reached the very session that was editing, as false alarms. A live
  session in another worktree still does. The model judge follows the same rule: a restarted agent is
  no longer told its work may duplicate its own earlier session's.
- A teammate adding to a test file you also edited is a low notice, no longer an alarm, unless you
  both changed the same test; an automatic claim on a test file no longer warns. These were every
  false alarm left in the benchmark ([docs/EVALS.md](docs/EVALS.md#false-alarms)).
- A "may duplicate" notice is sent once per pair of people, not again each time either intent is
  judged.
- A warning was shown again before every edit to a file a teammate had touched; in a simulated day
  almost every warning an agent saw was a repeat. A session is now shown a warning again only when
  something changed (a new teammate, a higher severity, what they did), a serious one at most every
  15 minutes while it lasts, a low one once. Warnings shown fell from 4.2 to 1.4 per person-hour
  with half the work overlapping, with no same-function warning lost; in the benchmark with real
  agents, from 107 to 44, every run still correct. Asking (`check_conflicts`)
  still gets everything; a refusal always shows.
- A teammate's change to other functions of a file you edited is a low notice (git merges those), as
  the check before an edit already rated it; the same function stays high.
- `pip install 'ensemble-agents[postgres]'` failed on Python 3.13: `pgserver` (the embedded Postgres)
  has no 3.13 wheels. The extra now skips it there; `postgresql://` URLs work, and `pgserver:` says
  it needs Python 3.12 or older.
- A prompt that gives context before its task ("You are …. Everyone works on `main`." then "Your
  issue: …") shared its context as the session's focus; it now shares the first sentence after a
  label such as "Your issue:" or "## Task".
- A warning that a teammate is changing the same code now says what they are working on and asks the
  agent to build on their work rather than write it again when it does the same thing.
- Hooks against a server that hangs no longer wait their full timeout on every tool call: after one
  slow failure they skip the server for 30 s. Requests have an overall deadline (a server sending a
  byte at a time held a hook indefinitely), answers are capped at 16 MB, a non-JSON answer is a clean
  error, and error text quoting a server's bytes is stripped of control characters.
- `land` against a hanging remote printed a traceback after 120 s; git now gives up on a stalled
  transfer after 30 s and `land` says why. Git sync and `land` keep a user's own `core.sshCommand`,
  `GIT_SSH_COMMAND` or `GIT_SSH` (git sync used to replace it).
- Git sync: a teammate whose clock runs behind no longer disappears, and a clock set back no longer
  makes their new work look like a replay (snapshots carry a sequence number).
- The server's 422 answer failed with a 500 on a lone surrogate in the request; validation errors no
  longer quote the input.
- The daemon's notes for sessions that never ask, and `hook.log`, are capped; the daemon's scans
  space out in big repositories (at most 10% of a core).
- Found by the scenario benchmark ([docs/BENCHMARK.md](docs/BENCHMARK.md)):
  - `ensemble land` stops once when teammates landed code, since your branch last met the remote, that
    imports files you changed (exit code 7): it rebased onto that code silently, and a test command
    that runs only your files' tests never reached theirs. Run again, it lands.
  - A person is no longer warned, before or after their agent's edit, about their own editor's edits
    ("your other agent session changed it", rated high).
  - Notices about edits made in a person's editor reach their agents: they went to the daemon's
    workspace session, which no agent reads.
  - `ensemble land` no longer refuses calls to a function a teammate is removing while it is still on
    the remote (it lands, with a warning to tell them): an agent was stuck waiting for a teammate who
    wasn't there. It refuses once the function is gone. Its check of whether the function is still
    there never matched with Apple's git, so every such function counted as gone.
  - The person changing a file's interface is told when a teammate starts writing a file that imports
    it, not only the teammate.
  - A prompt's task sentence (a session's focus, an inferred intent's title) is no longer cut at a line
    break.
- The daemon's outbox counts the task it is sending, so shutting down waits for the report being sent
  (it could exit before the last one finished), and a daemon test that only failed under load is stable.
- The daemon no longer records files a `git pull`, rebase or merge brought in as the puller's edits
  (teammates were warned that you had changed their own files). It waits while a rebase or merge is
  under way, and skips a change when the file reads as its last commit and that commit is someone else's.
- Git sync: a new agent session runs one sync round before its briefing, so it sees teammates who
  started just before it. It used to be told "Nobody else is active" until its daemon's first round
  (found by the dogfood trial, [docs/DOGFOOD_TRIAL.md](docs/DOGFOOD_TRIAL.md)).
- `ensemble up` on an install without the `server` extra says which extra to install. It used to start a
  server that crashed (the `mcp` extra brings uvicorn but not FastAPI) and then ask whether the port was
  in use. When the server does fail to start, `up` shows the last line of its log.
- `ensemble up` checks `--agents` before it sets anything up, and accepts `claude` (Claude Code is always
  set up).
- Hooks and the MCP server work with any install, including `pip install` into a virtualenv that is
  not on `PATH`: committed entries run a launcher that uses the install each clone recorded
  (`git config ensemble.python`), and fail visibly instead of silently when there is none.
- `ensemble install --scope local` no longer edits a team's committed files: it used to empty
  `.claude/settings.json` and rewrite `.mcp.json` with one machine's path.
- `ensemble join` checks the repo's config before registering, so a mismatch can no longer use up the
  member name. It no longer says to run `install` when the repo's committed hooks already work.
- `ensemble up` never prints a join code that was rotated, never starts a server in place of a team
  server that is down, and leaves `git status` clean for one-machine setups.
- `ensemble mcp` without the `mcp` extra says which extra to install instead of a traceback, and
  `ensemble doctor`, `install`, `join` and `up` check that the MCP server can start.
- `ensemble uninstall` removes a settings file it emptied instead of leaving `{}`.
- `ensemble doctor` checks the install the hooks will run, and suggests `ensemble up` when the local
  server is down.
- An agent that changes files with a script or `sed` instead of an edit tool is no longer told it
  changed them "outside your agent": while a hooked agent is mid-turn, the daemon records such changes
  as that agent's (tool `shell`).
- Teammates are no longer warned about merge conflicts with work that has already landed: the daemon
  re-reports a checkout within seconds of a commit, pull, rebase or push, instead of at its 2-minute refresh.
- Changelogs and release-note files no longer make every intent "overlap" every other one; merge
  prediction still covers them.
- Commands Ensemble prints for you to run use the full path when `ensemble` is not on `PATH`.
- `ensemble up` on a repo already set up no longer prints the join code again (`--show-join` does).
  Run in a second worktree, it says it uses that worktree's project instead of "Already on Ensemble".
- `ensemble doctor` says why the MCP entry is missing and where it looked for credentials. For a
  one-machine setup it points every repair at `ensemble up`.
- `ensemble serve` suggests `ensemble up --server` to create a project, as the README does.

### Changed
- A leaner protocol for agents: declare an intent only for multi-file or longer work, and
  `ensemble land` marks your open intents done when it lands the work they cover. In the benchmark this
  cut Ensemble's extra cost over plain git from 28% to 16%, and to nothing where work doesn't collide.
- Prompts are shared at the new `task` level by default: only the sentence that says what to do
  (≤200 characters), with emails, URLs, home folders and long numbers masked. The old default sent up
  to 1000 characters; `ensemble privacy --prompts full` brings that back.
- Warnings and team updates end with a one-line reminder about teammates' quoted text instead of the
  full notice (40% fewer tokens). The briefing, and anything flagged as a possible injection, still
  carry the full notice.
- The license is Apache-2.0 (it was MIT), matching the GitHub repository.
- `ensemble` and `ensemble --help` show the eight commands people use every day, grouped by when you
  need them. `ensemble help --all` lists every command; `ensemble help COMMAND` shows one.
- The README starts with three lines to get going, then team setup and everyday commands.
- A model judge (semantic overlap) runs in the background: declaring an intent no longer waits for it
  (a slow answer could exceed the client's 10-second timeout), and what it finds reaches both agents
  as notifications that quote its reason.
- The semantic judge also compares new work with intents finished in the last two hours, and tells
  the new work's author to reuse what has landed. It no longer sees changelog-like files, and its
  instructions say shared changelog entries are not a conflict.
- `declare_intent` and the session briefing ask agents to name any helper they will write, so the
  judge can see two agents about to write the same one.
- Semantic-overlap notices quote the judge's reason without the declarer's point of view.
- The semantic judge compares a new intent with every teammate's intent, including those whose files
  also overlap. A Claude verdict on such a pair is reported, and the notification quotes its reason
  ("may duplicate or collide with your work").

### Added
- `ensemble land` lands committed work one teammate at a time: it takes a landing turn on the git remote
  (waiting while someone else lands), rebases, refuses new calls to a function a teammate is removing,
  runs the team's tests (`--test CMD --save` keeps them in `.ensemble/team.json`) and pushes. Agents are
  told to use it.
- When an agent's edit removes a public function or changes its header line, teammates working on files
  that import it are told what changed (`def minutes(text) -> float` was removed), and so is anyone who
  starts importing the file within a day. Git merges such changes silently. Works over git sync, which
  now also carries each edit's imports, so the pre-edit "a teammate's file imports this" warning works
  between machines too.
- `ensemble sync --key` adds this machine's signing key to `.ensemble/keys/NAME.pub`. Once that file is
  committed, teammates accept work under NAME only when one of its keys signed it, which closes the
  trust-on-first-use gap and makes a new machine a reviewed change instead of `--trust`.
- Git sync snapshots are signed (`ssh-keygen -Y sign`, with a key made on each machine). Teammates pin a
  name's key the first time they see it and ignore snapshots on that name's ref it didn't sign, or old
  ones pushed again, so someone who can push to the repository can no longer pose as a teammate.
  `ensemble sync --trust NAME` accepts a teammate's new key after they move machines.
- `ensemble status` and `ensemble feedback` judge warnings by what agents did, since agents rarely rate
  them (none did in the dogfood trial): how many warned agents reacted within 30 minutes (a message to
  the teammate, a handoff request, a changed or dropped plan), and how many warned pairs later had a
  predicted merge conflict on the same file anyway.
- `ensemble privacy` shows what leaves your machine and changes it; `ensemble export` downloads what the
  server stores about you (`--all`: the project, admins); `ensemble forget` deletes your activity and
  messages, retires your name and, with git sync, removes your snapshot from the remote.
- Retention: activity older than `retention_days` (default 90) is deleted. Decisions are kept.

- The contract trial ([docs/CONTRACT_TRIAL.md](docs/CONTRACT_TRIAL.md), `run.py --trial contract`): one agent
  changes a function's contract while another starts calling it. With git sync they agreed on the new API
  by message first (no conflicts, $0.53 a run); without it, each rewrote the other's file (a conflict and a
  rejected push every run, $0.64).
- The dogfood trial ([docs/DOGFOOD_TRIAL.md](docs/DOGFOOD_TRIAL.md), `evals/dogfood_trial`): three agents
  change Ensemble's own code at once over git sync, compared with no Ensemble.
- Releases attach the VS Code extension (`ensemble-vscode-x.y.z.vsix`) to the GitHub Release, and
  publish it to the Visual Studio Marketplace and Open VSX when their tokens are set up.
- The README shows what `ensemble up` and `ensemble demo` print (`docs/demo.svg`, made by
  `scripts/demo_svg.py` from a real run).
- `ensemble mute` / `unmute`: stop your own warnings about a path, a teammate or a kind of warning for a
  while (4 hours by default, at most 30 days). A refused edit is never muted.
- Auto-quiet: when at least 5 of the team's ratings of a kind of warning in the last 14 days exist and
  60% or more say "not useful", low and medium warnings of that kind stop for everyone until ratings
  recover. The `auto_quiet` setting (on by default) turns it off. `status`, `feedback` and
  `mute --list` show what is quieted.
- [docs/OVERHEAD.md](docs/OVERHEAD.md) and `evals/overhead/measure.py`: what Ensemble adds to an agent's
  context, how long its hooks take, and the token difference on real Claude Code sessions.
- Git sync, for teams without a server: `ensemble up --git-sync` commits `.ensemble/team.json`; each
  teammate runs `ensemble up` in their clone. Every machine runs its own server, and each person's work
  is pushed to a hidden ref of their own on the repository's remote (`refs/ensemble/v1/members/<name>`)
  and mirrored into teammates' servers, so warnings and messages work as on a shared server, about half
  a minute behind. It refuses a remote anyone can read unless `--allow-public` is given.
  `ensemble sync` runs a round by hand, `--status` lists who was seen; `doctor` and
  `status` report it.
- `ensemble demo`: a pretend teammate on this machine's server starts working on a real function of
  the repository, and the demo shows the warning your agent gets before editing it. `--stop` removes it.
- Feedback on warnings: each warning carries a reference (`w12` before an edit, `n34` for a
  notification). Agents report wrong ones with the `rate_warning` tool, people with
  `ensemble feedback REF --not-useful --reason …`. `ensemble feedback` lists your recent warnings and
  the team's numbers; `ensemble status` shows how many warnings were judged not useful in 30 days.
- `ensemble update` updates the install the way it was made (uv, pipx or its virtualenv) and restarts
  the local server. Agent sessions replace a daemon still running the old version when they start,
  and `ensemble up` restarts a local server that does.
- Version handshake: a server refuses clients older than it supports (HTTP 426, with the update
  command), every answer carries `X-Ensemble-Version`, and `ensemble doctor` says which side to update.
- A one-line install: `curl -fsSL https://raw.githubusercontent.com/A-Ghaderi/ensemble/main/install.sh | sh`.
  It uses uv or pipx when present, otherwise a private virtualenv, and installs nothing system-wide.
- `ensemble up` also sets up the other agents installed on the machine (Codex CLI, Gemini CLI,
  Cursor). `--agents codex,gemini` picks them, `--agents none` sets up only Claude Code. On a team
  server it never edits an agent file the repository already tracks; it says how to add Ensemble to it.
- A "Deploy to Render" button (`render.yaml`) for a hosted team server with a persistent disk.
- [docs/USABILITY_TEST.md](docs/USABILITY_TEST.md): how to run a usability test with developers.
- PostgreSQL storage: `ENSEMBLE_DB=postgresql://…`, or `pgserver:FOLDER` for an embedded Postgres
  installed by pip (`pip install 'ensemble-agents[postgres]'`). The schema is generated from the SQLite
  migrations; the service test suite runs on both (`make test-postgres`, and in CI).
- One project across several repositories: `ensemble repo NAME` (and `--from OTHER_CHECKOUT` to add a
  repository to a project) prefixes the repository's paths with its name, so files with the same path
  in two repositories never collide. The GitHub App links several repositories
  (`--github-repo owner/a:backend,owner/b:web`).
- The semantic judge through any OpenAI-compatible endpoint, such as a local model (Ollama, LM Studio,
  vLLM): `ensemble up --judge openai --judge-url URL --judge-model NAME`, or `ENSEMBLE_SEMANTIC=openai`
  with `ENSEMBLE_JUDGE_URL` and `ENSEMBLE_JUDGE_MODEL`. Its verdicts count like Claude's.
- The GitHub App compares open pull requests with each other (merge conflicts, also for PRs from people
  who don't use Ensemble). With a model judge, it names work that a PR duplicates or contradicts:
  other open PRs and everyone's work in progress, inferred included. These findings never fail a
  check. A PR's author is also recognised by the GitHub account they joined with (database v9).
- `ensemble plan "<task>" --to alice,bob`: Claude splits a task into parts with no shared files and
  agreed interfaces, and assigns them. Overlaps between parts or with teammates' live work are flagged.
  `--send` records the plan as a decision, messages each part to its member and declares your own.
- `ensemble alerts slack|discord URL`: an admin sends the team's important notices (by default: high
  severity and above) to a Slack or Discord channel through an incoming webhook (database v8). Repeats
  of one subject are posted once per dedupe window; direct messages are never posted.
- A minimal VS Code extension (`editors/vscode/`): team activity in the status bar, and a warning
  when the open file is being worked on or claimed by a teammate.
- `ensemble login`: join with a GitHub account instead of a join code (GitHub's device flow). A project
  allows it with `ensemble settings --github-allow collaborators` (push access to the linked repo)
  and/or GitHub logins. The same account finds its member again on another machine. The server needs a
  GitHub OAuth App client id (`ENSEMBLE_GITHUB_CLIENT_ID`); the GitHub token is used once, never stored.
- Hooks for Codex CLI, Gemini CLI and Cursor: `ensemble install --agent codex|gemini|cursor` writes
  each agent's hook and MCP configuration. Their payloads are translated to the Claude Code handlers,
  so they get the same briefing, edit checks and team updates (Cursor: briefing and recording only).
  Codex `apply_patch` edits are checked and recorded per file.
- `ensemble run -- <command>` for agents without hooks (Aider, or anything else): a session for as
  long as the command runs, and the daemon records the files it changes as that session's edits.
- Sessions can be from Gemini CLI or Aider (database v6).
- Inferred intents: an agent that edits without declaring an intent gets one inferred from its prompt
  and the files and definitions it writes, marked "inferred" in briefings, `ensemble intents` and the
  dashboard. A model judge compares it with everyone's work and compares it again as it drifts (at most
  every 30 seconds, also when no further edit comes). A declared intent replaces it. Prompts are now
  shared up to 1000 characters (was 280), so the judge sees the task and not only a prompt's preamble.
- Edits send the signatures (header lines, never bodies) of the definitions they write, so the judge
  can tell two helpers that do the same thing apart from unrelated work. `share_signatures: false`
  turns this off.
- `ensemble deploy compose|fly|render`: the files to run a team server (Docker with Caddy for
  automatic HTTPS, Fly.io or Render), with a fresh admin token kept in a private file, and the steps
  to run.
- `ensemble up --service`: the local server as a login service (launchd or systemd), so it survives
  reboots and crashes. `ensemble down` removes it.
- `ensemble up --judge auto|claude-code|off`: the local server's semantic judge, remembered across
  restarts.
- `ensemble serve --admin-token-file`: read the admin token from a file.
- `ENSEMBLE_SEMANTIC=claude-code`: the semantic judge through the Claude Code CLI and its login, for
  people with Claude Code but no API key. It gets no tools, MCP servers or settings.
- `ensemble up`: one command from a plain git repo to a coordinated one. It starts a local server if
  needed, creates the project, installs the hooks and prints the line for other clones. Run in another
  worktree of the same repo, it joins the same project. `ensemble down` stops the local server.
- README: a troubleshooting section, what to commit, where data lives, a teammate install step, and
  who a claim binds. `ENSEMBLE_CREDENTIALS` and the XDG folders are documented.
- `evals/newcomer_trial/`: fresh agents set Ensemble up from the docs alone, checked by `doctor` and by
  a real Claude Code session that must receive the team briefing and connect the MCP server. Three
  rounds, with results, in [docs/NEWCOMER_TRIAL.md](docs/NEWCOMER_TRIAL.md).
- Security policy, issue and pull request templates, and project URLs in the package metadata.
- `evals/semantic_trial/`: six teammates in three pairs whose tasks share code or behaviour but no
  files, run on the team-trial harness (`--suite`, `--judge`).
- `evals/team_trial/`: a harness that runs headless Claude Code teammates on a real repository with and
  without Ensemble, with hidden acceptance tests and a red-team mode.

## [0.1.0] - 2026-12-18 (not published)

First release.

### Coordination
- Shared server (FastAPI + SQLite) tracking sessions, declared intents, file and symbol claims, edits,
  the import graph, team decisions and messages, with a live dashboard.
- Claude Code integration: hooks inject a team briefing at session start, check every edit against
  teammates' work (`allow` / `warn` / `deny` by policy: advisory, guarded, strict), record edits, and
  deliver team updates. An MCP server (`ensemble mcp`) gives the same coordination to any agent.
- CLI for people and CI: `init`, `join`, `install`, `doctor`, `status`, `claim`, `msg`, `decide`, `check`, …
- Optional semantic overlap between intents, judged by Claude.

### Live mode
- `ensemble daemon`, one per checkout: pushed team updates on every tool call, edits made outside agents
  (editor, formatter, checkout) detected from git, and a background outbox so hooks never wait on the network.
- Merge-conflict prediction from changed line ranges and blob ids (never code), checked against real
  `git merge` in `scripts/eval_merge_prediction.py`. `ensemble conflicts` and a status line.
- GitHub App: an "Ensemble" check run and a single, updated comment on each pull request.

### Safety
- Teammate-written text reaches agents quoted and defused, with a standing notice. Likely injections are
  flagged, can't escalate their urgency, and are reported on the dashboard; decisions that read like
  orders to agents are refused.
- Credentials are redacted from prompts before they leave the machine, and from all shared text on the server.
- Token rotation, member revocation (closes open streams), join-code rotation, single-use stream
  tickets for the dashboard, per-member rate limits, and limits on exclusive claims.

[Unreleased]: https://github.com/A-Ghaderi/ensemble/compare/v0.2.2...HEAD
[0.2.2]: https://github.com/A-Ghaderi/ensemble/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/A-Ghaderi/ensemble/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/A-Ghaderi/ensemble/releases/tag/v0.2.0
