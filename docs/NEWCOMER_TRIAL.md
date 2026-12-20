# Newcomer trial: can someone set Ensemble up from the docs alone?

Fresh Claude Code agents (Claude Sonnet 5.5, headless) each got a plain machine (no Ensemble, no `pipx`,
no `uv`), a git repo, the README and `docs/`, and one job a new user would have. Nobody helped them.
They had to report every point where the docs or the tool made them guess. We fixed what they found
and ran the trial again, three rounds in all.

**Short answer.** After two rounds of fixes, every session that followed the docs ended with a
working setup, checked by a real Claude Code session in that checkout. The first round had found
real bugs, including one that broke a team's committed files.

## The four jobs

| Scenario | Starting point | Done when |
|---|---|---|
| `solo` | a repo; run two agents in parallel on this machine | both checkouts on the same project; `doctor` passes in both; a Claude Code session in the second one gets the team briefing and the `ensemble` tools |
| `lead` | a repo and a teammate machine to invite | a team server on port 9876; an `INVITE.md` whose join line works for a stranger's clone; the lead's own checkout passes `doctor` and gets the briefing and tools |
| `teammate` | a clone of a repo already on Ensemble, and the lead's two-line message | `doctor` passes; the briefing and tools work |
| `fixit` | a one-machine setup "after a reboot": server stopped, `.mcp.json` deleted | `doctor` passes; the briefing and tools work |

Each ran twice per round. Every check is mechanical: `ensemble doctor`, the project ids, and a real
`claude -p` session started in the checkout from a fresh shell. That session passes when its
SessionStart hook injected the briefing and the `ensemble` MCP server reports `connected`.

## Results

| Round | Valid sessions | Passed | Cost | Median time |
|---|---|---|---|---|
| 1 (first build) | 6 (2 cut off by a usage limit) | 3 | $1.80 | 1.2 min |
| 2 (after round 1's fixes) | 8 | 8 | $1.68 | 3.0 min |
| 3 (after round 2's fixes; stricter check: the MCP server must connect) | 8 | 6, plus 2 that were trial artifacts (below) | $1.48 | 3.2 min |

Raw data, with paths and join codes removed: [evals/newcomer_trial/results/](../evals/newcomer_trial/results/).
In total, $4.96 for 22 valid sessions.

**The two round-3 failures were trial artifacts:**
- `solo-1`: the agent moved Ensemble's config into its own work folder, to stay inside the folder
  it was told to use. It then pointed Claude Code there by hand. Its own `doctor` passed; the
  checker's `doctor`, run with the default folders, found no credentials. The session's Claude Code
  check passed. (The README now has a troubleshooting line for exactly this mismatch.)
- `fixit-1`: the agent repaired everything, and the checker's session got the briefing: the daemon
  log shows the hook ran. But the model answered "NONE" when asked to quote it. Two re-runs of the
  same check passed. The checker now reads what the hook injected, not the model's reply.

## What the trial found, and what changed

**Round 1: bugs**
- `ensemble install --scope local`, which a newcomer used to work around a `PATH` problem, emptied the
  team's committed `.claude/settings.json` and rewrote `.mcp.json` with one machine's path. A plain
  `git commit -a` would have broken every teammate. A local install now never edits committed files.
- Committed hooks ran a bare `ensemble`, so a virtualenv install that was not on `PATH` silently got
  no hooks. Hooks and the MCP server now run a launcher that finds the install each clone recorded,
  and fails loudly when there is none.
- `ensemble join` registered the member name before checking the repo's config, so a typo in the URL
  used up the name for good. It now checks first.
- `ensemble up` kept printing a join code after it had been rotated.
- `doctor` told users of a one-machine setup to run `ensemble serve`, which would have started an
  empty server on another port. It now says `ensemble up`.

**Round 2: the docs**
- The README said teammates need no extras. The MCP server needs `[mcp]`, and without it the
  `ensemble` tools were missing, with no error anyone saw. `doctor`, `install`, `join` and `up` now
  check that the MCP server can start.
- A troubleshooting section, the virtualenv commands, where data lives, what to commit, how join
  codes work, and how to keep a team server up.

**Round 3: polish**
- Commands that Ensemble prints (`ensemble status`, `ensemble up`) now use the full path when
  `ensemble` is not on `PATH`.
- `ensemble up` on an existing setup no longer prints the join code again (`--show-join` does), and
  its help says it also restarts and repairs.
- `doctor` says why the MCP entry is missing, and for a one-machine setup points every repair at
  `ensemble up`. When credentials are missing it names the file it looked in.
- `ensemble serve` suggests `ensemble up --server` for the next step, as the README does.
- The README has the non-pipx install next to the teammate step, what Claude Code asks on the first
  start (trust the folder, approve the `ensemble` MCP server), and how to stop and restart a team
  server without losing its admin token.

**Left as they are**
- `ensemble daemon status` exits 1 when no daemon runs, which one agent found surprising in a
  combined shell command. This matches other status commands.
- Two agents on one machine that both ran `ensemble up` are the same member. A claim one of them
  takes still binds the other. A claim the person takes with the CLI does not. The README explains
  this under *Who a claim binds*.

## Limits

- Each scenario ran twice per round: enough to find friction, not enough to measure a rate.
- The agents were Claude Code, reading every word of the docs. Real newcomers skim more and are less
  methodical, so expect them to hit more friction.
- Everything ran on one macOS machine with Python 3.12. Linux, Windows (WSL) and older Pythons were
  not tested here; CI covers Linux and 3.10 to 3.13.
- The `lead` scenario's "team server" was on localhost. TLS and a real network were out of scope.

## Running it

```bash
python evals/newcomer_trial/run.py --root /tmp/nt --all --runs 2   # every scenario, twice (~$1.50 on Sonnet 5.5)
python evals/newcomer_trial/run.py --root /tmp/nt --scenario fixit --run 3
python evals/newcomer_trial/analyze.py --root /tmp/nt             # the table, failed commands and FRICTION notes
```

The first run builds the wheel, a docs snapshot and the app repo under `--root`. Sessions run one at a
time, because `ensemble up` uses port 8787.

Sessions run with `--max-budget-usd`. They use the Claude Code login of the machine. A session that
hits a usage limit is marked INVALID, not FAIL.
