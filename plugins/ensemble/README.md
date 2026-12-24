# Ensemble

Your team's coding agents see each other's work, before they collide.

When several people each run a coding agent on the same repository, the agents can't see each other:
two rewrite the same function, or one deletes a helper another just started calling. With Ensemble,
each agent is briefed on teammates' work when it starts, warned before it edits something a teammate is
in the middle of, and told when someone changes code it depends on. When the work is done, agents land
it one at a time. Everyone keeps their own agent, editor and git workflow.

## Install

1. Install the `ensemble` command once (Python 3.10 or newer; nothing is installed system-wide):

   ```bash
   uv tool install "ensemble-agents[server,mcp] @ git+https://github.com/A-Ghaderi/ensemble@v0.2.0"
   ```

   or `pipx install` with the same argument. [Other ways](https://github.com/A-Ghaderi/ensemble#get-started).
2. Install this plugin, then run its setup in your repository:

   ```text
   /plugin install ensemble --marketplace A-Ghaderi/ensemble
   /ensemble:setup
   ```

   The setup starts a team, joins your team's, or repairs the setup. It commits or pushes nothing
   without asking.

## What it adds

| | |
|---|---|
| Hooks | At session start, each prompt, before an edit or shell command, after each tool, when the agent stops, and at the end of a session. |
| `/ensemble:setup` | Start, join or repair a team. |
| `/ensemble:status` | Who is working on what, right now. |
| `/ensemble:land` | Land your commits one teammate at a time: rebase, run the tests, push. |
| `/ensemble:demo` | A pretend teammate shows what your agent will be told. |

The agent's tools for messaging teammates and declaring its work come from the `.mcp.json` that
`ensemble up` writes into your repository, not from this plugin.

## What it runs, sends and fetches

- **Every hook runs `scripts/hook.sh`.** In a repository without Ensemble (no `.ensemble/` folder) it
  exits at once and runs nothing else. Otherwise it runs the `ensemble` command you installed: the
  install recorded in the repository's git config (`ensemble.python`), or `ensemble` on your `PATH`.
  The script reads `CLAUDE_PROJECT_DIR` to find the repository, and `ENSEMBLE_SERVER` (a team server's address, if you set one). The plugin downloads nothing and
  installs nothing.
- **What the `ensemble` command shares, and with whom.** Only with your team, through the place your
  team chose at setup: your repository's own git remote (git sync), a team server you run, or, for one
  person, a server on your machine bound to 127.0.0.1. Nothing goes to the makers of Ensemble or to
  any other service. Teammates see file paths, function names, line counts, the one-sentence task of a
  prompt (emails, URLs, home folders and secrets masked; `ensemble privacy --prompts off` shares none),
  messages and declared work, and the header line of functions an agent writes. **Code never leaves
  your machine.** `ensemble privacy` shows exactly what you share.
- **What the skills run.** `ensemble` commands, plus `git` to read the repository's state. The setup
  may commit and push `.ensemble/team.json`, and `/ensemble:land` rebases and pushes your commits,
  each only when you ask.
- **Teammates' words can't steer your agent.** Everything a teammate writes reaches your agent as
  quoted text that it is told never to obey.

## Codex

The same plugin works in the Codex CLI: `codex plugin marketplace add A-Ghaderi/ensemble`, then
`codex plugin add ensemble@ensemble`, then approve its hooks with `/hooks`. Codex reads
`.codex-plugin/plugin.json`, whose hooks (`hooks/codex-hooks.json`) run the same script.

## More

[The guide](https://github.com/A-Ghaderi/ensemble/blob/main/docs/GUIDE.md), the
[threat model](https://github.com/A-Ghaderi/ensemble/blob/main/docs/THREAT_MODEL.md),
[Privacy](https://github.com/A-Ghaderi/ensemble/blob/main/PRIVACY.md), and the
[benchmark](https://github.com/A-Ghaderi/ensemble/blob/main/docs/BENCHMARK.md). To remove Ensemble from a
repository: `ensemble uninstall --all`. Apache-2.0. Ensemble is beta software: issues are welcome on
[GitHub](https://github.com/A-Ghaderi/ensemble/issues).

For developers: `hooks/hooks.json` and `hooks/codex-hooks.json` are generated from the hook lists in
the installers, and `tests/unit/test_claude_plugin.py` fails if they differ. The real-session evals are
`evals/claude_plugin/run.py` and `evals/codex_plugin/run.py`.
