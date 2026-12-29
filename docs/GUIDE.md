# The Ensemble guide

Everything Ensemble does, in depth. New here? Start with the [README](../README.md): it gets you running
in a minute. This guide picks up from there.

**Contents:** [The Claude Code plugin](#the-claude-code-plugin) · [With a team](#with-a-team) · [Every day](#every-day) · [Landing](#landing-ensemble-land) ·
[Why not just specs / AGENTS.md / git?](#why-not-just-specs--agentsmd--git) · [Live mode](#live-mode) ·
[GitHub App](#github-app-optional) · [What an agent experiences](#what-an-agent-experiences) ·
[Other agents](#other-agents) · [Several repositories](#one-project-several-repositories) ·
[Splitting a task](#splitting-a-task-ensemble-plan) · [Slack and Discord](#alerts-in-slack-or-discord) ·
[VS Code](#in-your-editor-vs-code-people-in-the-loop) · [Policies](#policies) ·
[Semantic overlap](#semantic-overlap-optional) · [Troubleshooting](#troubleshooting) ·
[Privacy & security](#privacy--security) · [Architecture](#architecture) · [Development](#development)

## The Claude Code plugin

```text
/plugin install ensemble --marketplace A-Ghaderi/ensemble
```

The plugin is installed once per person, not per repository. It brings:

* **The hooks** (briefing, edit checks, sharing edits, messages). In a repository that isn't on
  Ensemble they exit at once, in about 3 ms, without starting Python, so the plugin costs nothing in
  your other projects.
* **Skills:** `/ensemble:setup` (starts a team, joins your team's, or repairs the setup; if the
  `ensemble` command is missing it says how to install it, and installs nothing itself), `/ensemble:status`, `/ensemble:land` and
  `/ensemble:demo`.
* **A nudge** at session start in a clone whose team uses Ensemble (`.ensemble/team.json` is
  committed) but which hasn't joined yet: "run `/ensemble:setup`".

The `ensemble` tools (declare intent, message a teammate, …) come from the repository's `.mcp.json`,
which `ensemble up` writes, so they appear only where Ensemble is set up. The plugin doesn't add an
MCP server to every project.

**Without the MCP server.** `ensemble up --no-mcp` gives this clone's agents (Claude Code, Codex,
Gemini CLI, Cursor) no Ensemble MCP server, and takes ours out where it was. A config file the team
committed is left alone. The hooks still brief, warn and hold; at session start the agent is told the
command for each tool (`ensemble intent`, `ensemble msg`, `ensemble intent-done`, `ensemble decide`, …).
What an agent runs from its shell counts as its session's, like a tool call. Cursor's hooks can't show
team updates after the session starts, so without the server its agent is told to run `ensemble inbox`.
The choice is remembered in the clone's git config, so a later `ensemble up` keeps it, and
`ensemble up --mcp` turns the server back on. The directory edition of the plugin
(`plugins/ensemble-agents`) sets up this way: Claude's plugin directory takes no plugin that leads to
a local MCP server, except from Verified organizations.

**Nothing runs twice.** With the plugin enabled, `ensemble up` writes no hooks to
`.claude/settings.local.json`, only `.mcp.json`. A clone that already has Ensemble hooks in its own
settings (from before the plugin, or committed by a team server's `--scope project`) keeps them, and
the plugin's hooks step aside there. `ensemble doctor` says which one is in charge.

The plugin's version follows Ensemble's; Claude Code picks up a new one when you run
`/plugin marketplace update ensemble`, or at startup if you turned auto-update on for it.

## With a team

**No server: git sync.** Everyone already shares the repository's remote, so Ensemble can use it:

```bash
# The lead, once, in the repo:
ensemble up --git-sync
git add .ensemble/team.json && git commit -m "Use Ensemble" && git push

# Every teammate: the install line above, then in an up-to-date clone:
ensemble up
```

Each machine runs its own small server, and each person's work (intents, claims, recent edits,
unmerged changes, messages; never code) is pushed to a hidden ref of their own,
`refs/ensemble/v1/members/<name>`. It's not a branch: it shows up in no pull request, and in
`git log --all` only as one commit per teammate. While agents work, the daemon syncs every 10 seconds,
so a teammate's work arrives in about half a minute. Pushing uses your usual git credentials. Anyone
who can push to the repository can write these refs, so each snapshot is signed with a key made on your
machine (`ssh-keygen -Y sign`, as git signs commits); teammates remember that key the first time they see
your name and ignore snapshots on your ref it didn't sign. To have teammates trust only your committed keys,
run `ensemble sync --key` and commit `.ensemble/keys/NAME.pub`: from then on only work signed by a key in
it counts, and moving to a new machine is a reviewed one-line change. Without that file, a name's key is
remembered the first time it's seen, and after moving machines teammates run `ensemble sync --trust NAME`. Anyone who can read the repository can read the refs, so `up --git-sync` refuses a remote anyone can read (a public repository)
unless you pass `--allow-public`. `ensemble sync` runs a round by hand and `ensemble sync --status`
lists who was seen. Pick unique names (`ensemble up --as NAME`; the default comes from
`git config user.name`).

**Git sync in Claude Code cloud sessions.** A cloud session pushes through GitHub's proxy, which takes
branches only, so there the snapshot goes to the branch `ensemble/sync/<name>` instead of the hidden ref
(with `[skip ci]` in its message, so it starts no CI). Each session runs on a fresh VM, so it syncs under
a name of its own, `<name>-cloud-<4 hex>` (the base from `--as`, `ENSEMBLE_NAME` or `git config
user.name`), and teammates trust it the first time they see it. The proxy adds credentials to every
request, so a cloud session can't tell whether the remote is public: it relies on the check made when
the lead committed `.ensemble/team.json`, and starting a team there needs `--allow-public`. The cloud
can't delete branches either: from your own machine, `ensemble sync --prune` deletes sync branches not
updated for 7 days (`--prune DAYS` to choose).

The Ensemble plugin doesn't load in cloud sessions, and each one starts on a machine without Ensemble.
So a team that uses them commits Ensemble's hooks: `ensemble install --scope project`, then commit
`.claude/settings.json` and `.mcp.json`. In a cloud session the committed session-start hook installs
Ensemble with uv (about 3 s) and runs `ensemble up` before briefing the agent; elsewhere it does
nothing extra, and teammates with the plugin are fine too (the plugin steps aside for committed hooks).
Git in a cloud session is configured as "Claude", so every teammate's cloud sessions would sync as
`claude-cloud-…`: set `ENSEMBLE_NAME` to your name in the cloud environment's **Environment
variables** (claude.ai/code, the environment's settings) so teammates see `<you>-cloud-…`.

**A team server** is faster (instant), and needed for the GitHub App, Slack/Discord alerts and a team
dashboard. Pick one:

* **One click:** [![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/A-Ghaderi/ensemble)
  It runs on a paid *starter* instance (Render keeps data on disks only for paid instances). The admin
  token is in the service's *Environment* tab.
* **Your own host:** `ensemble deploy compose --domain ensemble.example.com` (any host with Docker,
  automatic HTTPS), `ensemble deploy fly` or `ensemble deploy render`. Each writes the files and prints
  the steps. More in [docs/DEPLOYMENT.md](DEPLOYMENT.md).

```bash
# The lead, once, in the repo:
ensemble up --server https://ensemble.example.com --admin-token <admin token>
git add .ensemble/config.json .claude/settings.json .mcp.json   # `up` lists the files, other agents' too
git commit -m "Use Ensemble" && git push

# Every teammate: the install line above, then in an up-to-date clone (the lead's `up` printed this):
ensemble join https://ensemble.example.com --project <id> --code <join-code> --name sara
```

**Joining with GitHub instead of a code.** When the server has a GitHub OAuth App
(`ENSEMBLE_GITHUB_CLIENT_ID`, see [docs/DEPLOYMENT.md](DEPLOYMENT.md)), the lead runs
`ensemble settings --github-repo acme/shop --github-allow collaborators` (or a list of GitHub logins).
Teammates then run `ensemble login` in the clone, enter the code GitHub shows, and they're in.
On a new machine, `ensemble login` again finds the same member; the token on the old machine stops
working. For a private repo add `--private-repo`, so the server may check your access to it. The
GitHub token is used once and never stored.

On the first start in a team repo, Claude Code may ask you to trust the folder and to approve the
project's `ensemble` MCP server (from the committed `.mcp.json`); approve both. Codex asks you to
approve its hooks once, in `/hooks`.

## Every day

Mostly nothing: the agents coordinate by themselves. Each one is briefed on the team when it starts,
warned before it edits a teammate's work, and told when someone changes what it depends on. When you
want to look or steer:

```bash
ensemble status                              # who is working on what, right now
ensemble plan "add CSV export" --to alex,sara  # split a task into parts that don't collide
ensemble msg sara "I'll take the API side"   # a message her agent sees on its next step
ensemble land                                # land your commits: wait your turn, rebase, test, push
ensemble dashboard                           # the live dashboard
ensemble feedback                            # rate warnings that were wrong; see how often they miss
ensemble report                              # this week: conflicts predicted and avoided, and what it cost
ensemble mute docs/ --for 2h                 # no warnings about docs/ for two hours (or --from NAME, --kind KIND)
ensemble update                              # the latest version, installed the way you installed it
ensemble help --all                          # everything else
```

### Is it worth it? `ensemble report`

```
Ensemble report: the last 7 days  (this checkout and your team)

Conflicts
  3 predicted for you: 2 avoided (landed without a conflict), 0 caught by `land`, 1 happened anyway, 0 not landed yet
    shop/cart.py  merge/warned with sara, 5d ago → avoided
    …

Warnings before an edit
  58 edits checked: 4 warned (about 3 files), 1 blocked by a teammate's claim
  After a warning, the agent did not make that edit 2 of 4 times

Landings
  6 `land` runs: 5 landed, 1 stopped at a rebase conflict, 0 stopped by Ensemble's checks, 0 by tests

What it cost
  ≈21,400 tokens of context added to your agents in 97 messages, ≈$0.06 at $3 per million input tokens
  session briefings 9,800, updates after edits 6,100, checks before edits 3,900, MCP tool results 1,600
  First reads only: later turns re-read this context, mostly from the prompt cache.

The team
  9 warnings; after 9 shown, agents acted on 4 (messaged, asked for a handoff, changed their plan) and …
```

The week in numbers, for deciding whether to keep Ensemble on (and the data a pilot reports). A
conflict is *predicted* when your agent was warned or blocked before an edit, or a merge conflict was
predicted between you and a teammate; *avoided* when you later landed that file without a conflict.
The checkout's part comes from a local record in `.git/ensemble-ledger.jsonl` (sizes and paths, never
text; never sent; `ensemble uninstall` deletes it); the team's part from the server. `--days 30` looks
further back, `--price` sets the dollars per million input tokens, `--json` gives the raw numbers.
`--share` replaces names with "you" and "teammate-1" … and file paths with "file-1.py" …, for sending
outside the team (a pilot's organizer, say); [PILOT.md](PILOT.md) is the tester's page.

## Landing: `ensemble land`

When several agents work at once, most of the friction is at the end: a push refused because a
teammate pushed first, a rebase conflict, a fix commit after the rebase showed a break. `ensemble land`
lands committed work one teammate at a time:

1. It takes the team's **landing turn**, a ref on your git remote (`refs/ensemble/v1/landing`), and
   waits, saying for whom, while someone else lands. A turn left by a crash frees itself after 15 minutes.
2. It **rebases** on the latest `origin/<branch>`. A conflict stops it with the files to resolve, and
   frees the turn.
3. It **refuses** a change that adds calls to a function a teammate removed or renamed on the remote
   (Ensemble told you about it; git would merge the two silently). `--force` if it's still there under
   that name. While the teammate hasn't landed the removal yet, it only warns: your calls work on the
   remote, and their `land` stops to check them.
   It also stops, once, when teammates have just landed code that imports a file you changed: the tests
   it runs next may not reach their code. It names the files; check them, then run `ensemble land` again.
4. It runs the team's **tests**: `ensemble land --test "make test" --save` keeps the command in
   `.ensemble/team.json`; commit it so everyone lands with the same one.
5. It **pushes**, and frees the turn. On a feature branch it pushes the rebased branch for its pull
   request (`--onto main`).

Agents are told to land this way. It works with git sync and with a team server: all it needs is a
remote everyone pushes to. Exit codes tell an agent what to do next (3 conflict, 4 tests, 5 no turn yet,
6 a removed function is still called).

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
  function is a real conflict. Python, TypeScript/JavaScript, Go and Java are read to the same depth
  (definitions, headers, public API, imports; [measured](EVALS.md#code-intelligence-per-language));
  Rust, Kotlin, C#, Swift, C and Ruby by simpler patterns.
* **Dependency impact.** If you change `billing/money.py`, the agent working on a file that *imports* it
  hears about it. When an edit removes a public function or changes its header line (`def total(items)`
  becomes `def total(items, tax)`), that agent is told exactly what changed, and so is anyone who starts
  importing the file within a day. Git merges such changes without a conflict; the calls break anyway.
* **Intents = shared plans.** Agents declare what they're about to do. Overlaps are found by
  scope, by symbol and by meaning (an optional Claude-powered semantic judge).
* **Leases, not locks.** Every claim has a TTL and is renewed by activity. Sessions that stop responding expire on their own.
* **Fail-open.** If the server is down, agents keep working (configurable to fail-closed).
* **Team decisions** form a living spec. They are injected into every new agent session.
* **Live dashboard** for the humans.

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
  people when a real `git merge` would conflict. Measured accuracy is in [docs/EVALS.md](EVALS.md);
  a trial with five real coding agents, with and without Ensemble, is in [docs/TEAM_TRIAL.md](TEAM_TRIAL.md).
  A benchmark of 25 team scenarios, with and without Ensemble, is in [docs/BENCHMARK.md](BENCHMARK.md).
  To test it with people: [docs/USABILITY_TEST.md](USABILITY_TEST.md).
* **No waiting on the network.** Edits and heartbeats go through the daemon in the background.

```bash
ensemble daemon status        # or start | stop | restart
ensemble install --statusline # show the team and urgent notes in Claude Code's status line
```

Turn it off with `ENSEMBLE_DAEMON=off` or `"daemon": false` in `.ensemble/prefs.json`. Hooks then
talk to the server directly. macOS and Linux only for now.

## GitHub App (optional)

Install the Ensemble GitHub App on the repository and every pull request gets an **Ensemble** check
plus one comment that is kept current. It lists teammates whose unmerged work overlaps the PR, other
open PRs it will conflict with, and whether a merge conflict is certain or likely. With a model judge it
also names work elsewhere that the PR duplicates or contradicts. It updates when *their* work
changes, too.
Server setup: [docs/DEPLOYMENT.md](DEPLOYMENT.md#github-app-optional). Then:
`ensemble settings --github-repo owner/name`.

## What an agent experiences

| Moment | What happens |
|---|---|
| Session start | Gets a briefing: who is active and on what, declared intents, claimed files, team decisions, unread messages, and the coordination protocol. |
| Every prompt | Receives new team updates that matter to it (someone changed a file it is working on, a message, a new decision). |
| Before each edit | `allow` (silent), `warn` (context added: who, what, when, which symbol), or `deny` (exclusive claim, with how to resolve it). A warning the session was just shown is not shown again until something changes (a new teammate, a higher severity, what they did); a serious one is repeated at most every 15 minutes while it lasts, a low one ("edited other parts of the file") once per session. A refusal always shows. A medium or high warning holds the edit back once, with the warning as the reason: Claude Code shows text a hook adds before an edit only with the edit's result, so otherwise the agent would read it after editing. The agent's retry goes through, since the warning isn't shown again. `ENSEMBLE_HOLD=off` turns this off. |
| Before a shell command that writes files | The same check, for each file the command's text shows it writes and that already exists in the repository: `sed -i` and `perl -i` targets, `>`/`>>` redirects (heredocs too), `tee`, the destination of `cp`/`mv`, and `open(…, "w")` or `write_text` in `python -c`. A command that writes nothing returns at once. What the text doesn't show (a script that writes files) is still recorded when the file changes. |
| After each edit | Edit recorded with symbols and line deltas, a lease on the file is renewed, the import graph is updated, and affected teammates are notified. |
| After any tool call | New team notes, read from the local daemon's inbox (no server call). |
| Before stopping | If an urgent note arrived during the turn (say, a predicted merge conflict), it is asked to read it first. Happens once per turn. |
| Deliberately | MCP tools: `declare_intent`, `check_conflicts`, `claim`, `release`, `send_message`, `request_handoff`, `complete_intent`, `record_decision`, `team_status`, `file_history`, `inbox`, `rate_warning`. |

What it costs: about 1,000 extra input tokens per request in Claude Code (mostly cached), and 35 to 65 ms
per hook. Warnings and updates add text only when something overlaps. Measurements: [docs/OVERHEAD.md](OVERHEAD.md).

## Other agents

Claude Code is the default. Other agents get hooks of their own, so a team can mix them:

| Agent | Set up | What works |
|---|---|---|
| Codex CLI | The Ensemble plugin (below), or `ensemble install --agent codex` (`.codex/hooks.json`, `.codex/config.toml`); either way, approve the hooks with `/hooks` in Codex | Everything in the table above. `apply_patch` edits are checked and recorded per file, and so are files written by shell commands (Codex often edits with `cat > file` or a Python one-liner). |
| Gemini CLI | `ensemble install --agent gemini` (`.gemini/settings.json`) | Everything in the table above. |
| Cursor | `ensemble install --agent cursor` (`.cursor/hooks.json`, `.cursor/mcp.json`) | Briefing at session start, prompts and edits recorded. No check before an edit; team updates come through the MCP tools. |
| Aider, anything else | `ensemble run -- aider --message "…"` | A session while it runs. The daemon records the files it changes as its edits (with symbols and signatures), so teammates are warned and the work is compared like any other. No context injection. |

Agents with an MCP client (Windsurf, for one) can also use the MCP server alone (`ensemble mcp`).
The CLI covers humans and CI. `ensemble uninstall` removes every agent's entries; `--all` also stops
the repository's daemon and removes its untracked `.ensemble/` files, git config and `.git/info/exclude`
lines, leaving the repository as it was (a committed `.ensemble/team.json` stays: it is the team's).

Cursor's hook format is documented only in beta notes and blog posts, and these hooks were tested
against recorded payloads, not a live Cursor. Gemini CLI hooks follow its published reference
(December 2026). Codex was tried with the real CLI ([docs/EVALS.md](EVALS.md#codex-plugin)).

### The Codex plugin

The plugin in `plugins/ensemble` also works in the Codex CLI: the same skills, and hooks of its own
(`hooks/codex-hooks.json`). This repository is a Codex marketplace too:

```bash
codex plugin marketplace add A-Ghaderi/ensemble
codex plugin add ensemble@ensemble
```

Then open `/hooks` in Codex and approve Ensemble's: Codex runs a plugin's hooks only once you trust
them, and only in a project you trust. With the plugin enabled, `ensemble up` writes only the MCP
server to `.codex/config.toml`, no hooks; a clone that already has Ensemble's hooks in
`.codex/hooks.json` keeps them, and the plugin's step aside, so nothing runs twice. Limits: the Codex
IDE extension and Codex cloud tasks don't run plugin hooks, so there Ensemble has only its MCP tools.

## One project, several repositories

A backend and its frontend, or a service and its client library, can share one project, so each
side's agents see the other side's work in progress, get its messages and are compared with it by
the semantic judge. Name each repository, then add the others from a checkout already on the project:

```bash
cd backend  && ensemble repo backend                  # in the repository already on the project
cd ../web   && ensemble repo web --from ../backend    # adds this one, with the same server and token
ensemble install                                      # then commit .ensemble/config.json in both
```

Paths then go to the server as `backend/src/app.py` and `web/src/app.py`, so files with the same name
never collide, and agents see which repository a teammate is in. Paths you give the tools stay
relative to your own checkout. Teammates join once, in any of the repositories. For the GitHub App,
link each repository with its name: `ensemble settings --github-repo acme/api:backend,acme/web:web`.
Name repositories before work starts: work already recorded keeps its old paths.

## Splitting a task: `ensemble plan`

```bash
ensemble plan "Add a --since flag to ensemble decisions and to the dashboard" --to alice,bob
ensemble plan --send
```

Claude splits the task into parts that touch different files, and spells out the interfaces between
them (function signatures, the meaning of a date) so parts that depend on each other agree up front.
It assigns the parts to the members you name. It sees the repository's file list, the definition
headers of the files that look relevant, and the team's live work, and it gets no tools. The plan is
then checked without the model: files in two parts, or in a teammate's live work, are flagged.

The plan is saved in the clone's `.git/ensemble-plan.json`; edit it if you like. `--send` records it as a
team decision, sends each teammate their part (their agent sees it on its next prompt) and declares your
own part as your intent. It uses the Claude API when credentials are set up (`ant auth login` or
`ANTHROPIC_API_KEY`, with the `semantic` extra), else Claude Code's `claude` and its login (`--via`).

## Alerts in Slack or Discord

An admin can send the team's important notices to a chat channel through an incoming webhook:

```bash
ensemble alerts slack https://hooks.slack.com/services/…        # or: discord https://discord.com/api/webhooks/…
ensemble alerts slack --test                                     # send a test message
ensemble alerts discord URL --min-severity medium                # default: high (predicted conflicts, blocks)
ensemble alerts                                                  # list channels (URLs shown masked)
ensemble alerts slack --off
```

Each alert names the member it is for, so the person whose agent is about to collide hears about it
even when no session is open. The same subject is posted once per dedupe window (at least a minute).
Direct messages between members are never posted. Only Slack and Discord webhook URLs over HTTPS are
accepted, and the URL is a secret: anyone with it can post to the channel.

## In your editor (VS Code): people in the loop

[`editors/vscode/`](../editors/vscode/) is a small extension with no dependencies. An **Ensemble** panel
in the activity bar shows:

* **Team:** every teammate's agents, live: what each is doing, its branch, the tasks it declared.
* **For you:** warnings and messages your agents got. Answer a message with *Reply* (the sender's
  agents get it as a message from you), or *Dismiss* it.
* **Approve interface changes:** when your agent changes or removes a function other files use, it
  waits here for you, showing the old and new signature and who uses it.
* **Daily digest** (the history button): what each person's agents did in the last 24 hours, and
  where their work collided. `ensemble digest` prints the same.

The status bar shows who is active and what waits for you, and you're warned when the file you open
is being worked on by a teammate, or is claimed. It runs the `ensemble` CLI of the clone, so it needs
no settings of its own. To try it: `code --install-extension` on a package built with
`npx @vscode/vsce package` in that folder, or open the folder in VS Code and press F5.

**Approving interface changes.** A team turns it on with `ensemble approvals --require on` (it writes
`.ensemble/team.json`; commit it). From then on, `ensemble land` pushes a change to a function other
files use only after a person approved it, in the panel or with `ensemble approve` in their own
terminal; `--force` doesn't skip it. An approval covers that exact change: if the agent changes the
signature again, it waits again. Agents are told about it right after the edit, and
`ensemble approve` refuses to run from an agent's shell, so a teammate's planted text can't talk an
agent into approving. This keeps a person in the loop; it is not a lock against a program that runs
as you and sets out to get around it.

## Policies

| Policy | Behaviour |
|---|---|
| `advisory` | Never blocks. Only informs. |
| `guarded` (default) | Blocks edits that collide with someone's **exclusive** claim. Otherwise warns; a medium or high warning holds the edit back once, and the retry goes through. |
| `strict` | Also blocks editing the same symbol someone else edited within the recent-edit window. |

**Who a claim binds.** A claim one of your agents takes (its `claim` tool, `ensemble claim` in
its shell, or automatically when it edits) counts against your other agents too: they are warned, and an exclusive claim blocks them, so
two of your parallel agents keep off each other's files. A claim you take yourself, with `ensemble claim`
in your terminal, counts against teammates and their agents, but not against your own agents, which act for you.

`ensemble settings --policy strict` (admins). Timing knobs: recent-edit window, auto-claim lease,
intent-claim lease, idle/expiry for sessions, notification de-duplication.

## Semantic overlap (optional)

Two agents can collide without touching the same files, for example *"change the JWT claims format"*
vs *"add token refresh to the mobile client"*, or two people each writing a byte-size formatter.
When a model is available, Ensemble compares each newly declared intent with everyone's active
work. It runs in the background, so declaring never waits on it. Both agents get a notice that
quotes the model's reason.

- **With Anthropic API credentials** (`ANTHROPIC_API_KEY` or `ant auth login`): used automatically
  (`claude-opus-5-5` at low effort, structured output, server-side refusal fallback).
- **With Claude Code only**: `ensemble up --judge claude-code` (remembered for this machine's server;
  for `serve`, `ENSEMBLE_SEMANTIC=claude-code`) asks through the `claude` CLI and its login, with no
  tools, MCP servers or settings. Each check takes a few seconds and about a cent. Use it for a server
  on your own machine: it spends the login of whoever runs the server.
- **With a local model** (nothing leaves your machines): any OpenAI-compatible endpoint, such as
  Ollama, LM Studio or vLLM: `ensemble up --judge openai --judge-url http://localhost:11434/v1
  --judge-model qwen3:8b` (for `serve`: `ENSEMBLE_SEMANTIC=openai`, `ENSEMBLE_JUDGE_URL`,
  `ENSEMBLE_JUDGE_MODEL`, optionally `ENSEMBLE_JUDGE_KEY`). Small models miss more and say more; we
  have not measured them the way [the trial](SEMANTIC_TRIAL.md) measured Claude.
- **None of these**: a word-matching heuristic, which misses most duplicates.

`ENSEMBLE_SEMANTIC=off` disables the model; `ENSEMBLE_JUDGE_MODEL` changes it. New work is also
compared with work landed in the last two hours, so an agent learns to reuse a helper a teammate just
merged.

Agents don't have to declare anything. With a model judge, an agent's prompt starts an inferred intent
as it arrives, so it is compared with teammates' work before the agent has written anything (the same
bug reported twice in different words is found then, not at the first edit). Without one, the intent is
inferred at the first edit, from the prompt and the files and definitions it has written. These intents show as "inferred",
and the model compares them like declared ones. As the work drifts (a new prompt, new files, new
helpers), it is compared again, at most every 30 seconds. Edits also send the **signatures** of the
definitions they write (`def format_size(n: int) -> str`, never the body), so the model can spot two
helpers that do the same thing under different names. How well this works with real agents: [docs/SEMANTIC_TRIAL.md](SEMANTIC_TRIAL.md).

## Troubleshooting

Start with `ensemble doctor` in the checkout: it checks the config, the server, your token, the hooks,
the MCP entry and the install the hooks will run, and prints the fix for each failure.

| Symptom | Fix |
|---|---|
| Claude Code shows no team briefing, or the `ensemble` tools are missing | `ensemble doctor`. For a one-machine setup, `ensemble up` fixes the usual causes at once: it starts the server again after a reboot (on the port the repo already uses) and puts back missing hooks or the `.mcp.json` entry. |
| `doctor`: "MCP server can start" fails | Install the `mcp` extra into the same install as `ensemble`: `pip install "ensemble-agents[mcp]"`. |
| A hook error says "Ensemble is not installed for this clone" | Run `ensemble install` in that clone (it records which install the hooks use). |
| `join` says the repo's config points at another server or project | Use the server URL exactly as in the committed `.ensemble/config.json` (`localhost` and `127.0.0.1` differ). |
| `up` says another Ensemble server runs on the port | Stop that server, or use `ensemble up --port <port>`. |
| Your agents ignore a claim you took with `ensemble claim` | By design: see *Who a claim binds* above. |
| `doctor` passes in your shell, but a Claude Code session gets no briefing | Start Claude Code with the same `XDG_CONFIG_HOME` / `ENSEMBLE_CREDENTIALS` as the shell that ran `up` or `join`: the hooks look for your token there. |
| You need the join line of a one-machine project again | `ensemble up --show-join` (it is printed only when the project is created). |
| Git sync: a teammate's work never arrives | `ensemble sync` shows what fails. Pushing and fetching use your usual git credentials for the remote (an SSH key or a credential helper; Ensemble never prompts). Both of you need a daemon running (any agent session starts it) or to run `ensemble sync`. |
| Git sync: "someone else also syncs as NAME" | Two people got the same name from `git config user.name`: one of you runs `ensemble up --as another-name`. |
| `doctor`: "too old for the server" | `ensemble update` on this machine. If the *server* is too old, whoever runs it updates it. |
| A warning was wrong | Tell Ensemble: your agent can call `rate_warning`, or run `ensemble feedback` to see recent warnings and rate one. `ensemble status` shows how often warnings were judged not useful, and, without anyone rating, how often a warned agent reacted (messaged the teammate, asked for a handoff, or changed its plan within 30 minutes) and how often the warned pair later had a predicted merge conflict on that file anyway. |
| Too many warnings | Mute what you don't need for a while: `ensemble mute PATH`, `--from NAME` or `--kind KIND` (edit, intent, claim, dependency, semantic, merge), for `--for 4h` by default. Mutes are yours alone and end by themselves, and a refused edit always shows. Rating helps too: when most of the team's ratings of a kind in the last 14 days say "not useful" (at least 5 ratings, 60%), low and medium warnings of that kind stop for everyone (`ensemble settings --auto-quiet off` turns this off). `ensemble mute --list` shows both. |

**Join codes.** One code serves the whole team and stays valid until an admin rotates it
(`ensemble join-code rotate`, e.g. after `ensemble revoke`). Each person joins once per machine.

**Keeping a team server up.** `ensemble deploy` sets up restarts for you (Docker `restart:
unless-stopped`, Fly and Render keep the machine running). By hand, `ensemble serve` runs in the
foreground: use the systemd unit in [docs/DEPLOYMENT.md](DEPLOYMENT.md), or on a Mac for a small
team `nohup ensemble serve --port 8787 --db ~/ensemble.db > ~/ensemble.log 2>&1 &`. Keep
`ENSEMBLE_ADMIN_TOKEN` set to the same value for every start (without it, `serve` makes a new admin
token each time); members' tokens live in the database and survive restarts. Stop it with
`kill $(lsof -ti tcp:8787 -sTCP:LISTEN)`; `ensemble down` only stops the server `ensemble up` started.

**Windows.** The client side works: hooks, the MCP server, `join`, `land`, `report` and the rest of
the CLI, with UTF-8 handled whatever the console's code page. What does not: the local daemon (it
needs Unix sockets; without it hooks talk to the server directly, a little slower, and git sync runs
only when you run `ensemble sync`), and `ensemble up`'s one-machine server is untested there; run the
team server on Linux, macOS or Docker. Claude Code runs hooks through Git Bash on Windows: install
Git for Windows, and set `CLAUDE_CODE_GIT_BASH_PATH` if Claude Code can't find it. The committed
`.mcp.json` starts the server with `sh`, which Git Bash puts on `PATH`. WSL works like Linux. Tokens
and keys are kept in your profile folder (`%USERPROFILE%\.config\ensemble`), which Windows keeps
private to you: the Unix file modes Ensemble sets elsewhere mean nothing there. CI runs the unit tests
on Windows; nobody has run a full team session on it yet.

**What to commit.** For a team server: `.ensemble/config.json`, `.claude/settings.json` and `.mcp.json`
(they hold no secrets or machine paths). For a one-machine setup made by `ensemble up`: nothing.

**Where things live.** Credentials: `~/.config/ensemble/credentials.json` (mode 0600). The server
`ensemble up` runs: `~/.local/share/ensemble/` (`server.db`, `admin_token`, `server.log`). Both follow
`XDG_CONFIG_HOME` / `XDG_DATA_HOME`; see [docs/DEPLOYMENT.md](DEPLOYMENT.md) for every variable.

## Privacy & security

* Code never leaves developer machines. The server stores **paths, symbol names, line counts,
  import edges**, intent text, the session's "focus" taken from each prompt, and (unless
  `share_signatures` is off) the header line of each function or class an agent writes, such as
  `def format_size(n: int) -> str`, never its body.
* **Prompts: only the task, by default.** Teammates see the sentence of a prompt that says what to
  do (≤200 characters), with role preambles skipped and emails, URLs, home folders and long numbers
  masked. `ensemble privacy --prompts full` shares up to 1000 characters; `--prompts off` shares
  nothing. `ensemble privacy` shows what leaves your machine. Settings are kept with your
  credentials, per project, and everything is redacted for secrets before it leaves.
* **Retention, export, forget.** Activity (edits, events, notifications, warnings, finished intents,
  the focus of ended sessions) is deleted after `retention_days` (default 90; `ensemble settings
  --retention-days N`). Decisions stay until someone retires them. `ensemble export` writes
  everything the server stores about you as JSON (`--all`: the whole project, admins).
  `ensemble forget` deletes your activity and messages, replaces your name everywhere with
  `forgotten-…`, and frees the name; with git sync it also deletes your snapshot from the remote.
  Admins can `ensemble forget NAME`.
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
  refused. Chat-role markup such as `</system>` is defused. A test sends the same attack through
  every channel a teammate can write to and checks that it reaches agents only quoted. See
  [docs/EVALS.md](EVALS.md) for how well the warning detector works, and why the quoting is what
  actually protects you.
* **Credentials are redacted** (API keys, tokens, passwords in `key=value` form, URL credentials,
  private keys) on your machine before any text leaves it (prompts, messages, intents, claim
  reasons, decisions, notes), and again on the server for all shared text.
* **No machine paths or host names.** A session's folder is sent as an opaque id (a hash salted with
  the project), never as a path, and your computer's name is not sent.
* **Checked automatically.** A test captures every request the client sends to a team server and
  every object written to the git remote during a scripted session, and fails if a function body, a
  secret, a full path, the host name or an email from a prompt is in any of them
  ([`tests/integration/test_payload_privacy.py`](../tests/integration/test_payload_privacy.py)).
* **Access control.** `ensemble token rotate` replaces your token. `ensemble revoke <name>` (admins)
  locks a member out at once: sessions end, claims are released, open streams close. Run
  `ensemble join-code rotate` afterwards. The dashboard opens its live stream with a single-use,
  60-second ticket, so tokens don't end up in proxy logs.
* **Abuse limits.** Rate limits per member (`ENSEMBLE_RATE_LIMIT`) with a stricter one for messages.
  Exclusive claims must name a directory or file (no `**`), last at most a day when made by hand, and
  are capped at 100 per member. Request bodies over 4 MiB are refused (`ENSEMBLE_MAX_BODY_BYTES`),
  and wrong join codes are rate limited per project.
* **Hardened edges.** The dashboard is served with a strict Content-Security-Policy (no inline
  script, no third-party origins). Hooks and the daemon ignore files whose symlinks lead out of the
  repository. Alert webhooks don't follow redirects.
* **Threat model.** [docs/THREAT_MODEL.md](THREAT_MODEL.md) lists what Ensemble protects, from
  whom, the test that backs each defense, the findings of the security review, and what a real
  agent did when a hostile teammate tried to take it over.

## Architecture

See [docs/ARCHITECTURE.md](ARCHITECTURE.md) for the domain model, conflict engine, hook
contract, HTTP API and roadmap. See [docs/DEPLOYMENT.md](DEPLOYMENT.md) for running it in production.

## Development

```bash
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
make check          # ruff format + lint, mypy --strict, the test suite: what CI runs
make simulate       # 3 simulated agents colliding and coordinating
make eval           # merge prediction vs real `git merge` on real repositories (see docs/EVALS.md)
.venv/bin/python scripts/simulate.py --keep-running   # …and leave the dashboard up to explore
```

See [CONTRIBUTING.md](../CONTRIBUTING.md) for the code layout, dependency rules and conventions.
