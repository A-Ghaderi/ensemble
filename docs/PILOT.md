# Trying Ensemble with your team

Thanks for trying Ensemble. This page is everything you need for a one-week trial: setup takes about
five minutes, and the rest happens while you work as usual.

**What it is.** When several people each run a coding agent on the same repository, the agents
can't see each other. Ensemble lets them: each agent is briefed on teammates' work when it starts,
warned before it edits something a teammate is in the middle of, and told when someone changes code
it depends on. You keep your own agent, editor and git workflow.

**What we want to learn.** Whether those warnings save you work, which ones are noise, and whether
setup works without help. Ensemble is beta software; rough edges are what we're looking for.

## Before you start

- Two or three people working on **the same repository** this week, each with Claude Code
  (2.1.275 or newer, on your machine or in cloud sessions) or the Codex CLI.
- A **private** git remote everyone can push to (GitHub, GitLab, …). Ensemble uses it to share who
  is working on what, on a hidden ref; no server is needed. It refuses a repository anyone can read,
  since what it shares would be public too.
- macOS or Linux. Windows works for the command and hooks but not the background daemon.
- `uv` or Python 3.10 or newer.

## Set up (about five minutes)

**Everyone installs the `ensemble` command once**, from a terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/A-Ghaderi/ensemble/main/install.sh | sh
```

**One person goes first** (the lead), in their clone of the repository, inside Claude Code:

```text
/plugin install ensemble --marketplace A-Ghaderi/ensemble
/ensemble:setup
```

Tell it this is a team that shares the repository's git remote. It sets the repository up with git
sync and shows a file to commit: `.ensemble/team.json`. Commit and push it.

**Everyone else**, after pulling that commit, runs the same two lines in their own clone. The setup
sees the team file and joins you under your git user name.

Start a new Claude Code session afterwards, and approve the project's `ensemble` MCP server when
Claude Code asks: that gives your agent the tools to message teammates and declare its work.

**Using Codex instead** (the Codex CLI, not its IDE extension): install the same plugin there, then
approve its hooks in `/hooks` and ask Codex to set up Ensemble:

```bash
codex plugin marketplace add A-Ghaderi/ensemble
codex plugin add ensemble@ensemble
```

Codex runs a plugin's hooks only once you approve them, and only in a project you trust.

**Using Claude Code cloud sessions** (claude.ai/code) as well: the plugin doesn't load there, and
each session starts on a new machine without Ensemble. So the lead commits Ensemble's hooks once,
from their own clone:

```bash
ensemble install --scope project
git add .claude/settings.json .mcp.json && git commit -m "Ensemble for cloud sessions" && git push
```

Then a cloud session installs Ensemble itself when it starts (a few seconds) and joins the team;
on your own machine the committed hooks change nothing. Each person also sets `ENSEMBLE_NAME` to
their name under **Environment variables** in their cloud environment's settings, or every cloud
session shows up as `claude-cloud-…`. The default **Limited** network access is enough.

What's different there:
- A cloud session is a teammate of its own, `<you>-cloud-<4 letters>`: your laptop's agent is
  warned about it like about anyone else.
- GitHub's proxy takes branches only, so it shares through a branch `ensemble/sync/<name>` (no CI
  runs for it). These branches pile up: once a week, run `ensemble sync --prune` on your own
  machine.
- Its snapshots are unsigned (the cloud machine has no `ssh-keygen`), so teammates trust a cloud
  name the first time they see it.

Then check, from a terminal in the repository:

```bash
ensemble doctor     # every line should be ✓; each ✗ comes with its fix
ensemble status     # once two of you have started an agent, you should see each other
ensemble demo       # optional: a pretend teammate shows what your agent will be told
```

If setup fails, that's a finding: send us the output of `ensemble doctor` (it contains your
repository's path; edit it out if you prefer).

## During the week

Work as usual and start your agents as usual. Most of the time you'll notice nothing.

What you might see, in your agent's replies or the hook messages:
- **At the start of a session:** who else is working and on what.
- **Before an edit:** "bob's agent is changing `price_with_tax` in `shop/pricing.py` …". A
  serious warning holds the edit back once so your agent reads it first; when it tries again, the edit
  goes ahead, unless a teammate has an *exclusive* claim on the file.
- **While it works:** a teammate changed code yours depends on, or a teammate's message.
- **When you're done:** `ensemble land` (or `/ensemble:land`) lands your commits one teammate at
  a time: rebase, run the tests, push. Optional; plain `git push` still works.

**Please note two kinds of moments** (a line in a text file is plenty):
1. A warning or briefing that saved you work or a merge conflict.
2. A warning that was wrong, stale or noise. You can also rate it: `ensemble feedback` lists your
   recent warnings with a reference such as `n34` (agents' notices show it in brackets), then
   `ensemble feedback n34 --not-useful --reason "…"` (or `--useful`).

**If it gets in the way:**
- `ensemble mute PATH` (or `--from NAME`, `--kind KIND`) silences warnings for 4 hours.
- `/plugin disable ensemble` turns it off in Claude Code; `/plugin enable ensemble` back on.

## What leaves your machine

Never your code. Teammates' agents see the paths and function names you edit, line counts, the
header line of functions your agent writes (`def total(prices) -> int`, never the body), and one
sentence from each prompt that says what the task is (at most 200 characters, with emails, URLs
and long numbers masked). It travels on a hidden ref of your own git remote, signed with a key from
your machine. `ensemble privacy` shows it all; `ensemble privacy --prompts off` stops sharing
prompts. Details: [the guide](GUIDE.md#privacy--security).

## At the end of the week

Send whoever invited you:

1. **The report**, from the repository:

   ```bash
   ensemble report --json --share > ensemble-report.json
   ```

   It holds numbers only: warnings, edits, predicted conflicts and what became of them, landings,
   and how many tokens Ensemble added to your agents. With `--share`, names become "you" and
   "teammate-1", file paths become "file-1.py" and so on; no code, prompt, path or server address
   is in it. Read it before sending: it's plain JSON. Without `--share`, `ensemble report` shows
   the same week with the real names, for you.

2. **Your notes** from the week, and short answers to these:
   1. Did setup work on the first try? If not, where did it stop?
   2. Did a warning or briefing save you work or a conflict? Which, roughly?
   3. Which warnings were noise? About how many in the week?
   4. Did your agent do something odd because of Ensemble (stopped, asked, waited, refused)?
   5. Did it slow anything down that you noticed?
   6. Would you keep it on? What would make you?

## Removing it

```bash
ensemble uninstall --all   # in each repository: hooks, .mcp.json entry, daemon, local files and git config
ensemble down              # stop the local server (shared by your repositories)
uv tool uninstall ensemble-agents   # the command (or: pipx uninstall ensemble-agents)
```

and in Claude Code, `/plugin uninstall ensemble@ensemble` (in Codex: `codex plugin remove ensemble@ensemble`). A committed `.ensemble/team.json` is
the team's file: delete it with a normal commit when nobody uses Ensemble any more.

---

## For the organizer

- Pick 2–3 teams, each with people who really work on the same code this week; a team whose work
  never overlaps will only tell you Ensemble stays quiet (useful, but not the main question).
- Send each person a link to this page. Ask the lead to tell you when `ensemble status` shows
  everyone.
- Collect the reports and answers. The numbers to look at first: warnings shown and how often the
  agent then left the edit (`checks`), conflicts predicted and their outcomes (`conflicts`), tokens
  added (`context`), and the team's "not useful" ratings (`team.warnings`).
- The benchmark's false-alarm bar (at least 90% of alarms relevant where work collides,
  [EVALS](EVALS.md#false-alarms)) is the number to compare people's noise answers against.
