# Ensemble for coding teams

Your team's coding agents see each other's work, before they collide.

When several people each run a coding agent on the same repository, the agents can't see each other:
two rewrite the same function, or one deletes a helper another just started calling. With Ensemble,
each agent is briefed on teammates' work when it starts, warned before it edits something a teammate is
in the middle of, and told when someone changes code it depends on. When the work is done, agents land
it one at a time. Everyone keeps their own agent, editor and git workflow.

## Getting started

1. Install the `ensemble` command once, as described in
   [Get started](https://github.com/A-Ghaderi/ensemble#get-started) (Python 3.10 or newer; nothing is
   installed system-wide).
2. In your repository, run `/ensemble-agents:setup`. It starts a team, joins your team's, or repairs the
   setup, and writes Ensemble's hooks and tools into the repository. It commits or pushes nothing
   without asking.
3. Start a new Claude Code session, so it loads them.

## Skills

| | |
|---|---|
| `/ensemble-agents:setup` | Start, join or repair a team in this repository. |
| `/ensemble-agents:status` | Who is working on what, right now. |
| `/ensemble-agents:land` | Land your commits one teammate at a time: rebase, run the tests, push. |
| `/ensemble-agents:demo` | A pretend teammate shows what your agent will be told. |

This plugin is the skills alone: it has no hooks, scripts or servers of its own. The briefing and the
warnings before edits come from the hooks that `ensemble up` writes into the repository's
`.claude/settings.local.json`, and the agent's tools for messaging teammates from its `.mcp.json`. They
are active only in repositories you set up, and `ensemble uninstall --all` removes them.

## What it runs, sends and fetches

- **The skills run `ensemble` commands** (the command you installed), plus `git` to read the
  repository's state. The setup may commit and push `.ensemble/team.json`, and the land skill rebases
  and pushes your commits, each only when you ask. The plugin downloads and installs nothing.
- **What the `ensemble` command shares, and with whom.** Only with your team, through the place your
  team chose at setup: your repository's own git remote (git sync), a team server you run, or, for one
  person, a server on your machine bound to 127.0.0.1. Nothing goes to the makers of Ensemble or to
  any other service. Teammates see file paths, function names, line counts, the one-sentence task of a
  prompt (emails, URLs, home folders and secrets masked; `ensemble privacy --prompts off` shares none),
  messages and declared work, and the header line of functions an agent writes. **Code never leaves
  your machine.** `ensemble privacy` shows exactly what you share.
- **Teammates' words can't steer your agent.** Everything a teammate writes reaches your agent as
  quoted text that it is told never to obey.

## More

[The guide](https://github.com/A-Ghaderi/ensemble/blob/main/docs/GUIDE.md), the
[threat model](https://github.com/A-Ghaderi/ensemble/blob/main/docs/THREAT_MODEL.md),
[Privacy](https://github.com/A-Ghaderi/ensemble/blob/main/PRIVACY.md), and the
[benchmark](https://github.com/A-Ghaderi/ensemble/blob/main/docs/BENCHMARK.md). Apache-2.0. Ensemble is
beta software: issues are welcome on [GitHub](https://github.com/A-Ghaderi/ensemble/issues).

This folder is made for Claude's plugin directory: its skills are generated from
`plugins/ensemble/skills` by `scripts/directory_plugin.py`. The full plugin, with hooks, is in
`plugins/ensemble` (`/plugin marketplace add A-Ghaderi/ensemble`).
