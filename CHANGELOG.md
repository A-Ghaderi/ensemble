# Changelog

All notable changes to Ensemble. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.0] - 2026-12-18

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

[Unreleased]: https://github.com/OWNER/ensemble/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/OWNER/ensemble/releases/tag/v0.1.0
