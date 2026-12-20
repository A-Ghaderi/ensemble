# Contributing to Ensemble

## Setup

```bash
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
make check          # format check + lint + types + tests: what CI runs
```

## Code layout

```
src/ensemble/
  domain.py            Shared vocabulary: Literal types for statuses, modes, severities, events.
  paths.py             Repo-relative paths, glob patterns, symbol-name overlap.
  humanize.py          Relative times and text truncation for people and agents.
  codeintel/           Which symbols a change touches, and which files a file imports.
  planning.py          `ensemble plan`: a task split into parts by Claude, then checked for overlaps.
  client/              Local config + credentials, the HTTP API client, git helpers.
  daemon/              The per-checkout background process: socket server, SSE inbox mirror,
                       outbox, git watcher, working-set (diff ranges, blob ids) computation.
  integrations/
    claude_code/       Hooks (one process per tool call) and the settings installer.
    agents/            Codex, Gemini CLI and Cursor hooks (translated to Claude Code's), `ensemble run`.
    mcp/               MCP server: the coordination tools any agent can call.
  cli/                 The `ensemble` command.
  server/
    storage/           SQLite (and PostgreSQL) access: connection, migrations, repositories. The only SQL.
    records.py         TypedDicts for stored rows and composite results.
    errors.py          Domain exceptions (no HTTP in the domain).
    settings.py        Per-project settings with validation.
    conflicts.py       The conflict engine: pure functions, no I/O.
    merges.py          Merge-conflict prediction between two working sets: pure.
    pulls.py           Pull-request review (GitHub diff → findings → check/comment text): pure.
    github.py          GitHub App client (JWT, installation tokens, REST) behind a Protocol.
    semantic.py        Optional Claude-powered overlap judge.
    github_users.py    GitHub accounts for `ensemble login` (device flow tokens → users, push access).
    services/          Business logic, one service per aggregate, composed by `Ensemble`.
    api/               FastAPI: request schemas, routes, live event stream, error mapping.
  web/                 Dashboard: static ES modules, no build step.
editors/vscode/        A minimal VS Code extension (plain JavaScript) that runs the `ensemble` CLI.
```

### Dependency rules (enforced by `tests/unit/test_architecture.py`)

1. Everything a hook loads (`domain`, `paths`, `humanize`, `codeintel`, `client`, `daemon`,
   `integrations/claude_code`) uses the **standard library only**. Hooks run on every agent tool
   call, so they must start in milliseconds and must never break because a third-party package is
   missing. The MCP server and the CLI may use their optional dependencies (`mcp`, `uvicorn`).
2. Nothing outside `server/` imports from `server/`. Clients talk to the server over HTTP only. The
   one exception is `ensemble serve`, which starts `server.app`.
3. Inside `server/`, the layers go `api → services → storage`, and `conflicts`, `merges`, `pulls`
   and `semantic` stay pure. SQL lives only in `storage/`. HTTP concepts (status codes, requests) live only in `api/`.

## Conventions

* **Typing.** `mypy --strict` must pass. Never use a bare `dict` or `list`. Stored rows and API
  results are `TypedDict`s in `server/records.py`. Statuses, modes and kinds come from
  `ensemble.domain` as `Literal` types, never ad-hoc strings.
* **Errors.** Services raise `ensemble.server.errors` exceptions (`NotFound`, `PermissionDenied`,
  `Conflict`, `InvalidInput`, `Unauthorized`). Only `server/api` maps them to HTTP status codes. On
  the client side, `ApiError` and `Unreachable` are the only exceptions crossing module boundaries.
* **Fail open on the client.** Integrations must never crash or block an agent because Ensemble is
  unreachable or misbehaving, unless the user opted into `ENSEMBLE_FAIL_MODE=closed`.
* **One implementation of each helper.** Use `humanize` for times and truncation, `paths` for path
  handling and `client.git` for git. Don't re-implement them locally.
* **Teammate text is untrusted.** Anything a person typed (messages, intent titles and descriptions,
  claim reasons, decisions, focus) goes into agent-facing text only through `untrusted.quote()`, and
  teammate-supplied paths and patterns only inside backticks (they are cleaned when they arrive). New
  free-text request fields use the `Prose` type, and identifier fields use `Ident`
  (`server/api/schemas.py`). `tests/server/test_safety.py` holds the end-to-end rules.
* **Text for agents is product surface.** Messages injected into agent context must be short,
  specific (who, what, where, when) and actionable (what to do next).
* **Docstrings.** Every module explains *why it exists*. Public functions get a docstring when the
  name and types don't fully explain the behaviour. Comments explain non-obvious intent, never
  restate code.
* **Style.** `ruff format` (120 columns) and `ruff check` with the rules in `pyproject.toml`.
  Suppressions need a specific code and a reason: `# noqa: PLC0415 (lazy: keeps hooks stdlib-only)`.
* **Time.** Server code reads time only through the injected `clock`, so tests can control it.

## Tests

```
tests/
  conftest.py    shared fixtures: `clock`, `db`, `svc` (an `Ensemble`), `team`
  support/       test doubles and builders (FakeClock, Team) and the live multi-person harness
  unit/          pure logic: paths, codeintel, conflicts, Claude Code edit parsing, architecture rules
  server/        services against an in-memory database; the HTTP API via TestClient and real SSE
  integration/   a real server with the CLI, hooks and MCP server running as subprocesses
```

* New behaviour comes with a test. A bug fix comes with a test that failed before the fix.
* Server tests assert on the HTTP status a failure maps to (`status_code_for`), so service and API
  tests share one vocabulary.
* Use the `clock` fixture for anything time-dependent. Never `sleep` to wait out a TTL.
* `scripts/simulate.py` is an end-to-end scenario with three agents. Run it after changing
  coordination behaviour.
* Hook start-up time is part of the product. The quick `PostToolUse` path must not import
  `dataclasses`, `pathlib`, `tempfile`, `subprocess` or the HTTP client
  (`test_architecture.py` checks it). Measure with `scripts/eval_live.py`.
* Tests never start a real daemon unless they ask for one: `conftest.py` sets `ENSEMBLE_DAEMON=off`,
  and `tests/integration/test_daemon.py` turns it on in its own fixture with a short runtime dir.
* Changing `daemon/gitstate.py` or `server/merges.py`? Run `make eval` (real repos, real
  `git merge-tree`). CI requires F1 ≥ 0.95. See [docs/EVALS.md](docs/EVALS.md).

## Commits & PRs

Small, focused changes. The PR description says what changed for users and how it was verified.
