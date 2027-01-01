<p align="center">
  <img src="https://raw.githubusercontent.com/A-Ghaderi/ensemble/main/docs/assets/ensemble-icon.png" alt="Ensemble" width="96">
</p>

<h1 align="center">Ensemble</h1>

<p align="center">
  <b>Your team's coding agents see each other's work, before they collide.</b>
</p>

<p align="center">
  <a href="https://github.com/A-Ghaderi/ensemble/actions/workflows/ci.yml"><img src="https://github.com/A-Ghaderi/ensemble/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/python-3.10%2B-blue" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/license-Apache--2.0-green" alt="Apache-2.0">
  <img src="https://img.shields.io/badge/status-beta-yellow" alt="Beta">
</p>

---

When several people each run a coding agent on the same repository, the agents can't see each other.
Two of them rewrite the same function. One deletes a helper another just started calling. Both build
the same feature from two differently worded issues. You find out at merge time, or later.

**Ensemble gives every agent on the team a live picture of who is working on what.** Each agent is
briefed on teammates' work when it starts, warned before it edits something a teammate is in the middle
of, and told when someone changes code it depends on. When the work is done, agents land it one at a
time. Everyone keeps their own agent, their own editor and their own git workflow.

<p align="center">
  <img src="https://raw.githubusercontent.com/A-Ghaderi/ensemble/main/docs/demo.svg" alt="ensemble up, then ensemble demo: a pretend teammate edits total() and the agent is warned before editing the same function" width="760">
</p>

## Get started

### In Claude Code (recommended)

Install the `ensemble` command once, from a terminal (Python 3.10+; nothing system-wide):

```bash
curl -fsSL https://raw.githubusercontent.com/A-Ghaderi/ensemble/main/install.sh | sh
```

Then install the plugin from inside Claude Code, and let your agent set Ensemble up:

```text
/plugin install ensemble --marketplace A-Ghaderi/ensemble
/ensemble:setup
```

`/ensemble:setup` starts a team, joins your team's, or repairs the setup. On Claude Code older than 2.1.275, add the marketplace first:
`/plugin marketplace add A-Ghaderi/ensemble`, then `/plugin install ensemble@ensemble`.

### In Codex

The same plugin works in the Codex CLI:

```bash
codex plugin marketplace add A-Ghaderi/ensemble
codex plugin add ensemble@ensemble
```

Then approve its hooks with `/hooks` in Codex (Codex runs a plugin's hooks only once you trust them),
and ask Codex to set up Ensemble.

### In Claude Code cloud sessions

Plugins don't load in cloud sessions, so commit Ensemble's hooks once from your own clone
(`ensemble install --scope project`, then commit `.claude/settings.json` and `.mcp.json`). Each cloud
session then installs Ensemble and joins the team by itself. [Details](docs/GUIDE.md#with-a-team).

### From the terminal

```bash
curl -fsSL https://raw.githubusercontent.com/A-Ghaderi/ensemble/main/install.sh | sh
cd your-repo
ensemble up        # set this repository up (safe to re-run: it also repairs)
ensemble demo      # optional: a pretend teammate shows what your agent will be told
```

Then start your agents as usual. Give each agent its own checkout (`git worktree add ../your-repo-2`,
then `ensemble up` there).

<details>
<summary>Other ways to install</summary>

```bash
uv tool install "ensemble-agents[server,mcp] @ git+https://github.com/A-Ghaderi/ensemble@v0.2.2"
pipx install "ensemble-agents[server,mcp] @ git+https://github.com/A-Ghaderi/ensemble@v0.2.2"
```

The script uses uv or pipx when you have one, else Python 3.10+ and a private virtualenv in
`~/.local/share/ensemble`. Nothing is installed system-wide. It installs the latest
release, and `ensemble update` moves any of these to the newest one. Until the first release reaches PyPI,
every method installs from this repository.
</details>

## Use it with your team

Pick how your teammates' agents share their work. You can switch later.

| | **Git sync** (no server) | **Team server** |
|---|---|---|
| Good for | getting started; small teams | larger teams; Slack alerts, GitHub checks, a dashboard |
| Teammates see your work | in about half a minute | instantly |
| Runs on | your repository's own git remote | a small server you deploy (Docker, Fly.io, Render) |
| You run, once | `ensemble up --git-sync`, then commit `.ensemble/team.json` | `ensemble up --server URL --admin-token TOKEN`, then commit what it lists |
| Teammates run | `/ensemble:setup` (or `ensemble up`) | `/ensemble:setup` with the join line you send them |

With git sync, each person's work (never their code) travels on a hidden ref of the remote, signed with
a key from their machine. Server deployment, GitHub login and the rest: [the guide](docs/GUIDE.md#with-a-team).

Trying it with your team for a week? [docs/PILOT.md](docs/PILOT.md) is the one page each person needs:
setup, what they'll see, what to send back, and how to remove it (`ensemble uninstall --all`).

## What your agent gets

| When | What happens |
|---|---|
| **It starts** | A briefing: who is active and on what, claimed files, team decisions, messages for you. |
| **Before every edit** | A check against teammates' work. Silent when nothing overlaps; otherwise who, what and which function. A serious overlap holds the edit back once, so the agent reads why first; its retry goes through. Only an *exclusive* claim blocks. |
| **After every edit** | The edit is shared (paths, function names, line counts; never the code), and teammates whose code depends on it are told. |
| **While it works** | Teammates' messages and new conflicts arrive within one step; likely merge conflicts are flagged before they happen. |
| **When it's done** | `ensemble land` (or `/ensemble:land`): wait for the team's landing turn, rebase, run the tests, push. |

Agents also get tools to coordinate on purpose: declare what they're about to do, message a teammate,
ask for a handoff, record a decision the team should follow.

## Every day

Mostly nothing: the agents coordinate by themselves. When you want to look or steer:

| In Claude Code | In the terminal | |
|---|---|---|
| `/ensemble:status` | `ensemble status` | who is working on what, right now |
| | `ensemble msg sara "I'll take the API"` | a message her agent sees on its next step |
| | `ensemble plan "add CSV export" --to alex,sara` | split a task into parts that don't collide |
| `/ensemble:land` | `ensemble land` | land your commits, one teammate at a time |
| | `ensemble report` | this week: conflicts predicted and avoided, and what it cost |
| `/ensemble:setup` | `ensemble doctor` | check the setup, with the fix for each problem |

There's also a live dashboard (`ensemble dashboard`) and a [VS Code panel](docs/GUIDE.md#in-your-editor-vs-code-people-in-the-loop)
for answering agents' messages and approving changes to shared interfaces.

## Does it help?

We test Ensemble against plain git with real coding agents on scripted team tasks, and publish what we
find, including what didn't work ([full results](docs/BENCHMARK.md)):

- **Same correctness.** With good tests, capable agents untangle most collisions on their own. Ensemble
  hasn't made their work less correct: in the latest run, 81 of 81 runs right against plain git's 80
  of 81.
- **Collisions are found earlier,** while the work is still uncommitted, and agents settle them in
  messages before either one lands.
- **Less work done twice.** When two issues asked for the same thing in different words, plain git built
  it twice in 12 of 15 runs; with Ensemble, in 6 to 9 of 15 (latest run: 7 of 9 against 5 of 9).
- **Few false alarms.** 90% of its warnings were about a real collision, and none was false.
- **The cost:** 16–21% more where agents collide, and none extra when they work on different files.

## Your code stays yours

- **Code never leaves your machine.** Teammates see paths, function names and line counts, the one-line
  task of each prompt (with emails, URLs and secrets masked), and the header line of functions an agent
  writes. `ensemble privacy` shows exactly what you share, and lets you share less.
- **Teammates' words can't steer your agent.** Everything a teammate writes reaches your agent as quoted
  text it is told never to obey.
- **It fails open.** If the server is down, agents keep working.

More: [privacy policy](PRIVACY.md) · [privacy & security](docs/GUIDE.md#privacy--security) · [threat model](docs/THREAT_MODEL.md).

## Works with

| | |
|---|---|
| **Agents** | Claude Code (the plugin, or `ensemble up`). Codex CLI (the same plugin, or `ensemble install --agent codex`; tested with the real CLI). Claude Code cloud sessions (committed hooks). Gemini CLI and Cursor: `ensemble install --agent NAME` (experimental: not yet tried with the real tools). Anything else: `ensemble run -- <command>`. |
| **Languages** | Python, TypeScript/JavaScript, Go and Java, down to the function; Rust, Kotlin, C#, Swift, C and Ruby by simpler patterns. |
| **Systems** | macOS and Linux. Windows: the client side (hooks, CLI); run the server on Linux, macOS or Docker. |

## Learn more

- **[The guide](docs/GUIDE.md):** everything in depth: teams, landing, live mode, the GitHub App, other
  agents, policies, troubleshooting.
- **[Deployment](docs/DEPLOYMENT.md):** running a team server.
- **[Architecture](docs/ARCHITECTURE.md):** how it works inside.
- **[Benchmark](docs/BENCHMARK.md)** and **[evaluations](docs/EVALS.md):** what we measured.
- **[Contributing](CONTRIBUTING.md):** `make check` runs what CI runs.

Ensemble is beta software under the Apache-2.0 license. Issues and ideas are welcome on
[GitHub](https://github.com/A-Ghaderi/ensemble/issues).
