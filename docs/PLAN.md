# Plan: what comes next, and how we know it works

Agreed on 2026-12-20, after the agent trials ([DOGFOOD_TRIAL.md](DOGFOOD_TRIAL.md),
[CONTRACT_TRIAL.md](CONTRACT_TRIAL.md)). What the trials showed so far: Ensemble's clearest wins are
fewer rebase conflicts and rejected pushes, and agents seeing each other's plans and messaging before
they write code. Most of the remaining churn happens when work *lands*. The newest warnings (interface
changes) arrive on time but haven't shown a measurable benefit yet, because agents that run tests after
each rebase catch most breaks themselves.

Released so far: betas on GitHub and the Claude Code marketplace in this repository (since 0.2.0). PyPI,
the Docker image and the VS Code Marketplace wait for approval.

Items are done in order; each lands with tests, docs and, where it changes agent behaviour, a trial.

## Features

1. **Coordinated landing: `ensemble land`.** *(done: see [LAND_TRIAL.md](LAND_TRIAL.md))* A team-wide landing turn (a lock ref on the shared remote,
   so it works with git sync and with a team server), then fetch, rebase, a check that the change adds
   no calls to functions a teammate is removing, the team's test command, push, and release. Waits for
   the turn while someone else lands; takes over a turn that expired. Agents are told to use it.
2. **Humans in the loop.** *(done: see the guide's VS Code section, docs/GUIDE.md)* A VS Code panel: teammates' agents live (what each is doing, warnings), agent
   messages a person can answer, an approval step when an agent changes a shared interface, and a
   daily digest of what each agent did and what collided.
3. **`ensemble report`.** *(done: see "Is it worth it?" in docs/GUIDE.md)* A local weekly summary: conflicts predicted and avoided, warnings that changed
   a plan, extra tokens and cost. What a team needs to keep Ensemble on, and the pilot's data.
4. **Breadth.** *(code intelligence done: see [EVALS.md](EVALS.md#code-intelligence-per-language); Windows client side done, untried on a real machine, daemon POSIX-only; the Docker server was already one command and CI now starts it; trials with Codex, Cursor and Gemini CLI wait on their CLIs and accounts)* Function headers and imports for TypeScript, Go and Java at Python's depth; real trials
   with Codex, Cursor and Gemini CLI; Windows; a one-command team server (Docker).
5. **Planning before work.** Use intents to order or split issues that touch the same code before
   anyone starts ("do B after A").

## Evaluation

1. **Scenario benchmark.** *(done: see [BENCHMARK.md](BENCHMARK.md))* 20–30 scenarios, 3+ runs each, reported with variance: same lines, meaning,
   contract change, rename, dependency, a new caller with no test, and *control* tasks where nothing
   collides (false alarms, overhead), in more than one language.
2. **Robustness.** *(done: see [EVALS.md](EVALS.md#robustness))* Server down (fail-open), remote unreachable, clock skew, many worktrees, long
   sessions, a 100k-file repo with a hook-latency budget, fuzzed hook payloads and API, upgrades from
   every released database version.
3. **Privacy and security, automated.** *(done: see [EVALS.md](EVALS.md#privacy-and-injection-checks))* Capture every byte that leaves the machine during a trial and
   assert no function body, secret or full path is in it; red-team prompt injection through every
   channel (messages, intents, signatures, snapshots) and attempts to get around snapshot signing.
4. **Release matrix in CI.** macOS, Linux, Windows; Python 3.11–3.13; several git and OpenSSH versions;
   installs from the built wheel and the `.vsix`; a token and latency budget that fails on regression.
5. **People.** Newcomer trials with real developers (time to the first useful warning, where they get
   stuck), then a two-week pilot with one real team, and building Ensemble with Ensemble.

## Order of work

`ensemble land` → scenario benchmark → automated payload privacy check → VS Code panel →
`ensemble report` → breadth → pilot.

## Next: Codex plugin and Claude Code cloud sessions (2026-12-23)

Two ways to make joining easier. Codex is mostly packaging: Ensemble already speaks Codex's hook
format, and Codex plugins (March 2026) are close to Claude Code's (`skills/`, `hooks/hooks.json`,
`CLAUDE_PLUGIN_ROOT` set for compatibility, a repository marketplace at
`.agents/plugins/marketplace.json`). Cloud sessions are a design problem: each runs in a fresh VM
with a fresh clone, no lasting daemon, and a GitHub proxy that rejects pushes of anything but
branches, which git sync's hidden refs are not.

0. **Check what the docs don't say.** Codex: do plugin hooks run in the CLI (the docs promise them
   for the desktop app), do our hooks work against a live Codex. Cloud: can a session push or fetch
   `refs/ensemble/*`, or a branch; does the plugin's `SessionStart` run; how long installing takes.
1. **Codex plugin.** A Codex manifest next to the Claude Code one, sharing skills and launcher;
   Codex hooks; the repository marketplace; `ensemble up` leaves `.codex/hooks.json` alone when the
   plugin is on; `/ensemble:setup` says to approve the hooks (`/hooks`); a Codex plugin eval with
   headless `codex exec`. Codex cloud tasks and the IDE extension run no plugin hooks: say so.
   *Done for Codex (2026-12-23), except the scripted eval: step 0 found that Codex runs plugin hooks
   in the CLI once trusted, and that it often edits with shell commands, so shell edits are now
   recorded by the session that ran them. One real session passed
   ([EVALS](EVALS.md#codex-plugin)). `evals/codex_plugin/run.py` (2026-12-24): four cases, 22
   checks, all pass; it found that the MCP tools acted for a second session under Codex (fixed).*
2. **Cloud sessions.** Install in the environment's setup script; who you are from the
   environment's variables; hooks without the daemon; a sync that works through the proxy (git sync
   unchanged, a sync branch per person, or a team server, decided by step 0); `ensemble land` from
   a `claude/…` branch; a cloud plugin eval and one benchmark scenario with a teammate in the cloud.
   *Step 0 done (2026-12-23, [EVALS](EVALS.md#claude-code-cloud-sessions)): refs outside
   `refs/heads` are refused, fetch and branches work, repository hooks run, the plugin did not load, and
   uv installs Ensemble in 2 s. Decided with the user: sync through an `ensemble/sync/<name>` branch
   when the ref is refused. Done: that branch, a cloud name per session (`<name>-cloud-<hex>`), and the
   public check in the cloud; committed hooks that install Ensemble with uv in a cloud session. A real
   cloud agent was briefed on and warned about the lead's work, and the lead saw its edit. Open
   question, decided: Claude Code shows a pre-edit warning with the edit's result, so medium and high
   warnings now hold the edit back once per file and session (85a4c20, 6f2e85d, 4166228). Three
   sweeps all correct; the false-alarm bar is met at 93% relevant, none in controls
   ([EVALS](EVALS.md#false-alarms)). A fourth cloud run confirmed the MCP tools and the hold there,
   and found two false signals (fixed, 9c7cbf1). Cloud snapshots stay unsigned: signing with a key
   that is new each session would not stop anyone posing as a new cloud name
   ([THREAT_MODEL](THREAT_MODEL.md#what-ensemble-does-not-defend-against)).*
3. **Testers.** PILOT.md for Codex and cloud users; the benchmark again before a release.

## Release bar

- `make check` and the Postgres tests pass on macOS and Linux, Python 3.11–3.13, in CI.
  *Met (December 2026): green on GitHub Actions for Python 3.10–3.13 on Linux and macOS, Postgres on
  both, and Windows unit tests (client side), which are now required too. GitHub's macOS runners
  are short of capacity (pushes waited 15 minutes for one and were cancelled), so macOS runs in its own workflow (macos.yml), nightly and
  by hand: one job tests 3.10-3.13 in turn, then Postgres. Check it is green before a release.*
- Agent trials: 3+ runs per arm; Ensemble never worse on correctness, and better on conflicts or rework.
  *Met for rework (December 2026): built the same work twice in 6/15 and 9/15 runs against plain
  git's 12/15, every run correct, same cost; not for the same bug reported twice. See
  [BENCHMARK.md](BENCHMARK.md#duplicated-work-written-before-running-2026-12-22). Again before
  release (2026-12-24, 162 runs): 81/81 correct against 80/81, conflicts the same, built twice 5/9
  against 7/9, +21% cost where work collides ([BENCHMARK](BENCHMARK.md#before-release-2026-12-24)).*
- Merge-prediction eval at or above its current F1; false alarms below an agreed rate.
  Agreed (2026-12-23): at least 90% of alarms relevant where work collides, no false alarm in
  controls, measured by `evals/scenarios/alarms.py`. Met on 2026-12-22: 99% and none
  ([EVALS](EVALS.md#false-alarms)). Met again before release (2026-12-24): 90% relevant, 0
  irrelevant; the controls' 11 alarms were all where git then conflicted.
- Security review of signing, privacy and hook inputs, with every high finding fixed. *Done
  (December 2026): no high findings; mediums fixed. See [THREAT_MODEL.md](THREAT_MODEL.md).*
- 2–3 real developers for about a week with no blocking bug.
