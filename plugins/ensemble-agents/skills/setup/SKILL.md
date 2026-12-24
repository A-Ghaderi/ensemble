---
name: setup
description: Set up Ensemble in this repository so this person's coding agents coordinate with their teammates' agents. Checks that the ensemble command is installed (and says how to install it if not), then starts a team, joins one, or repairs the setup. Use when the user wants to start using Ensemble or join their team, or when Ensemble says it isn't installed or joined here.
---

# Set up Ensemble

Ensemble connects each teammate's coding agent to a shared picture of who is working on what, so agents
are briefed on teammates' work, warned before editing it, and land one at a time. `ensemble up` writes
Ensemble's hooks into the repository; the `ensemble` command does the work. Go through these steps in order and tell the user what you
found at each one. Never commit or push anything without the user's OK, and never install anything.

## 1. Is the `ensemble` command installed?

Run `ensemble --version`. If that fails, also try `"$(git config --get ensemble.python)" -m ensemble --version`.

If neither works, Ensemble isn't installed. Don't install it yourself. Tell the user it is a small
Python tool (Python 3.10+, nothing installed system-wide) that they install once, with the command in
https://github.com/A-Ghaderi/ensemble#get-started, and to run this setup again afterwards. Stop here.

If it is installed but the shell can't find it, it is often in `~/.local/bin`: use that path.

## 2. Which case is this repository?

Look before you ask:

- **`.ensemble/team.json` exists**: the team shares its work through git. Run `ensemble up --no-mcp`.
  It joins under the name in `git config user.name`; if that name is taken, ask the user for another and run
  `ensemble up --no-mcp --as NAME`.
- **`.ensemble/config.json` exists** (a team server) and `ensemble status` says this person isn't a
  member: they need the join line a teammate got from `ensemble up` or `ensemble join-code`
  (`ensemble join https://… --project … --code … --name …`). Ask the user for it and run it (if the
  team set up GitHub login, `ensemble login` works instead: it shows a code to enter on github.com).
  Then run `ensemble up --no-mcp`.
- **Neither**: Ensemble isn't set up here yet. Ask the user which fits:
  - *Just me, several agents or checkouts on this machine*: `ensemble up --no-mcp`.
  - *A team, no server*: `ensemble up --no-mcp --git-sync`, then commit and push
    `.ensemble/team.json` (ask first). Teammates install Ensemble and run this setup in their clone. Git sync refuses a
    repository anyone can read; never add `--allow-public` unless the user explicitly asks for it.
  - *A team server*: `ensemble up --no-mcp --server URL --admin-token TOKEN` (the person who runs
    the server has both). It prints the files to commit and the line teammates run.

If `ensemble up` reports a problem, follow what it says and run it again: it is safe to re-run.

## 3. Check it

Run `ensemble doctor` and fix anything it marks, as it says. Then tell the user:

- In Claude Code: start a new session to load the hooks `ensemble up` wrote into the repository's
  `.claude/settings.local.json`. They brief the agent on teammates' work and warn it before it edits
  theirs; the agent messages teammates and declares its work with the `ensemble` command
  (`ensemble msg`, `ensemble intent`), as its briefing explains.
- In Codex: if Codex is on this machine, `ensemble up` wrote its hooks too (`.codex/hooks.json`). Codex
  runs them only once you trust them: open `/hooks` in Codex and approve Ensemble's, then start a new
  session.
- Each agent should work in its own checkout (`git worktree add ../repo-2`, then run this setup there).
- The demo skill (`/ensemble-agents:demo` in Claude Code) shows a pretend teammate and the warning their agent
  would get.
