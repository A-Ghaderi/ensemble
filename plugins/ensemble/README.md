# Ensemble plugin for Claude Code and Codex

Your team's coding agents see each other's work, before they collide.

```text
/plugin install ensemble --marketplace A-Ghaderi/ensemble
/ensemble:setup
```

| | |
|---|---|
| `hooks/hooks.json` | The Ensemble hooks. Each runs `scripts/hook.sh`, which exits at once in a repository without Ensemble, and otherwise runs the clone's recorded `ensemble` install. |
| `skills/setup` | `/ensemble:setup`: install the CLI if needed (asks first), then start, join or repair a team. |
| `skills/status` | `/ensemble:status`: who is working on what. |
| `skills/land` | `/ensemble:land`: land your commits, one teammate at a time. |
| `skills/demo` | `/ensemble:demo`: a pretend teammate shows what your agent will be told. |

In the Codex CLI: `codex plugin marketplace add A-Ghaderi/ensemble`, `codex plugin add ensemble@ensemble`,
then approve the hooks in `/hooks`. `.codex-plugin/plugin.json` points Codex at `hooks/codex-hooks.json`,
whose hooks run `scripts/hook.sh codex <Event>`; the repository's `.agents/plugins/marketplace.json`
lists the plugin.

There is no MCP server here on purpose: the repository's `.mcp.json`, written by `ensemble up`, adds the
`ensemble` tools only where Ensemble is set up.

`hooks/hooks.json` is generated from the hook list in `src/ensemble/integrations/claude_code/installer.py`,
and `tests/unit/test_claude_plugin.py` fails if the two differ (or if `hooks/codex-hooks.json` differs from
the Codex list in `src/ensemble/integrations/agents/installer.py`). The real-session evaluation is
`evals/claude_plugin/run.py`. More: [the guide](../../docs/GUIDE.md#the-claude-code-plugin).
