---
name: setup
description: Set up Ensemble in this repository so this person's coding agents coordinate with their teammates' agents. Installs the ensemble command if it is missing (with the user's OK), then starts a team, joins one, or repairs the setup. Use when the user wants to start using Ensemble or join their team, or when Ensemble says it isn't installed or joined here.
---

# Set up Ensemble

Ensemble connects each teammate's coding agent to a shared picture of who is working on what, so agents
are briefed on teammates' work, warned before editing it, and land one at a time. This plugin brings the
hooks; the `ensemble` command does the work. Go through these steps in order and tell the user what you
found at each one. Never commit, push or install anything without the user's OK.

## 1. Is the `ensemble` command installed?

Run `ensemble --version`. If that fails, also try `"$(git config --get ensemble.python)" -m ensemble --version`.

If neither works, Ensemble isn't installed. Tell the user it is a small Python tool (Python 3.10+,
nothing installed system-wide) and offer **one** install command, then run it only after they agree:

- they have `uv`: `uv tool install "ensemble-agents[server,mcp] @ git+https://github.com/A-Ghaderi/ensemble"`
- they have `pipx`: `pipx install "ensemble-agents[server,mcp] @ git+https://github.com/A-Ghaderi/ensemble"`
- otherwise: `curl -fsSL https://raw.githubusercontent.com/A-Ghaderi/ensemble/main/install.sh | sh`

Then check `ensemble --version` again. If the shell can't find it, the installer printed where it went
(often `~/.local/bin`): use that path.

## 2. Which case is this repository?

Look before you ask:

- **`.ensemble/team.json` exists**: the team shares its work through git. Run `ensemble up`. It joins
  under the name in `git config user.name`; if that name is taken, ask the user for another and run
  `ensemble up --as NAME`.
- **`.ensemble/config.json` exists** (a team server) and `ensemble status` says this person isn't a
  member: they need the join line a teammate got from `ensemble up` or `ensemble join-code`
  (`ensemble join https://… --project … --code … --name …`). Ask the user for it and run it. If the team
  set up GitHub login, `ensemble login` works instead (it shows a code to enter on github.com).
- **Neither**: Ensemble isn't set up here yet. Ask the user which fits:
  - *Just me, several agents or checkouts on this machine*: `ensemble up`.
  - *A team, no server*: `ensemble up --git-sync`, then commit and push `.ensemble/team.json` (ask
    first). Teammates install the plugin and run its setup skill in their clone. Git sync refuses a
    repository anyone can read; never add `--allow-public` unless the user explicitly asks for it.
  - *A team server*: `ensemble up --server URL --admin-token TOKEN` (the person who runs the server has
    both). It prints the files to commit and the line teammates run.

If `ensemble up` reports a problem, follow what it says and run it again: it is safe to re-run.

## 3. Check it

Run `ensemble doctor` and fix anything it marks, as it says. Then tell the user:

- In Claude Code: Ensemble's hooks are active now. Its tools (`declare_intent`, `send_message`, …)
  come from the repository's `.mcp.json`: start a new Claude Code session to load them, and approve the
  project's `ensemble` MCP server when Claude Code asks.
- In Codex: Codex runs a plugin's hooks only once you trust them. Open `/hooks` in Codex and approve
  Ensemble's, then start a new session. Its tools come from the repository's `.codex/config.toml`, which
  Codex reads once the project is trusted.
- Each agent should work in its own checkout (`git worktree add ../repo-2`, then run this setup there).
- The demo skill (`/ensemble:demo` in Claude Code) shows a pretend teammate and the warning their agent
  would get.
