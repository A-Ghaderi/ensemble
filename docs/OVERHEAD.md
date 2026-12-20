# What Ensemble costs your agent

Ensemble adds text to your agent's context and runs a small program at some of its steps. These are
the measured costs, so you can decide whether it is worth it for your team.

Measured on 2026-12-20 on an Apple Silicon laptop, with Claude Code 2.1.353 and Claude Sonnet 5.5.
The setup was one teammate working on the same function. To reproduce:

    python evals/overhead/measure.py --root /tmp/ensemble-overhead --claude

## Tokens per request

One-turn `claude -p` sessions in the same repository, with and without Ensemble. The table shows the
median of 3. Input counts every token Claude Code sends, cached or not.

| Setup | Input tokens | Cost of the request |
|---|---:|---:|
| Without Ensemble | 17,358 | $0.0018 |
| With Ensemble | 18,369 | $0.0019 |

That is about **1,000 extra tokens per request, 6% of an empty session**. Most of it is cached after
the first request, so it is billed at the cache-read rate. In a real session the context grows with
your code and the conversation, so the share gets smaller.

## What the extra text is

| What | When | Size |
|---|---|---:|
| Team briefing | once, at session start | ~340 tokens |
| MCP server instructions | every request | ~160 tokens |
| MCP tool names (14 tools) | every request | ~150 tokens |
| MCP tool schemas | only when the agent looks a tool up (see below) | ~2,700 tokens |
| Warning before an edit | only when the edit overlaps a teammate's work | ~130 tokens |
| Team updates after a tool call | only when there is news (a message, a teammate's new work) | ~60 tokens |
| Prompt hook | only when there is news | 0 when quiet |

Claude Code loads MCP tool schemas only when the agent searches for a tool. Some agents load every
MCP schema into every request, and there Ensemble's tools cost about 2,700 tokens per request. If
that is too much for you, remove the `ensemble` entry from that agent's MCP settings. Its hooks keep
working: edits are still checked and warnings still arrive. The agent just can't declare intents or
send messages itself.

A quiet team costs only the fixed part. Warnings and updates appear only when something overlaps.

## Time per step

Claude Code starts a new process for each hook. Medians of 15 runs:

| Hook | When it runs | Median | p90 |
|---|---|---:|---:|
| Python start, for comparison | | 16 ms | 20 ms |
| After a tool call (reads, searches) | after every tool call | 34 ms | 35 ms |
| Before an edit | before every edit | 63 ms | 63 ms |
| On a prompt | each prompt you send | 55 ms | 56 ms |

Most of an agent's tool calls are reads and searches. Those take the quick path, which reads the
local inbox and never calls the server. A model reply takes seconds, so the hooks add less than 1% to
a session's wall time.

With git sync (no server), session start also runs one sync round, a `git push` and a `git fetch`,
so the briefing includes teammates who started just before. Against a remote on the same computer
it took about 145 ms. With a hosted remote, add two network round trips. Each git command is cut
off after 8 seconds, and the briefing comes either way.

## Trimmed after measuring

- Teammate text in a warning or update used to carry the full safety notice every time, which was
  about 75 tokens. It now carries a one-line reminder of about 30 tokens. The briefing still has the
  full notice, and any text flagged as a possible injection gets the full notice again.
