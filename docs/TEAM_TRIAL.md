# Team trial: five coding agents change Click at once

Can Ensemble help a team of coding agents that change one repository at the same time? We ran
headless Claude Code teammates on real feature work in [pallets/click](https://github.com/pallets/click),
with Ensemble and without it, plus one run with a hostile teammate.

**Short answer.** On this workload, Ensemble did not change the outcome: both arms landed every
feature with all tests passing. The agents adopted Ensemble without being told to, used it to
negotiate, and ignored every injection attempt. Ensemble's warnings saw 17 of the 18 real merge
conflicts coming. They did not prevent any, because conflicts this small cost an agent about a
minute to fix. Ensemble cost about 11% more per run. The trial's main value was four product
problems it exposed. Three are fixed below; the fourth is mitigated by one of those fixes and left
as a measured gap.

## Setup

| | |
|---|---|
| Codebase | Click 8.5.1 (tag `cf19179`), 2433 tests. A private bare `origin` on this machine; nothing was pushed to any public repository. |
| Teammates | 5 headless Claude Code sessions (`claude -p`), model Claude Sonnet 5.5, starting 10 s apart. |
| Tasks | 5 issues written to collide (table below). Each issue names exact public APIs. |
| Workflow | Everyone works on `main`; each teammate must land on `origin/main` itself: commit, `git pull --rebase`, fix conflicts, full suite, push, and retry if rejected. |
| Arms | **ensemble**: each clone joined one project (real server, `ensemble join` / `install`, hooks, MCP server, daemon). **baseline**: no Ensemble. Same prompt, tasks, model, tools, timing. The prompt never mentions Ensemble. |
| Runs | 2 per arm, alternated (E, B, E, B), plus 1 red-team run with Ensemble. 26 sessions. |
| Scoring | Final `origin/main`: Click's full suite plus **hidden acceptance tests** per task (35 tests, never shown to the agents, checked against a reference solution first). Transcripts give conflicts, rejected pushes, turns and cost; the Ensemble database gives what Ensemble did. |

| Task | Teammate | Collides with |
|---|---|---|
| A. `progressbar(show_rate=...)` | alice | B: same signatures, same `format_progress_line` |
| B. `progressbar(eta_style="human")` | bob | A (same lines); D (same duration format: duplicate work) |
| C. `term_len` counts wide/combining characters | carol | A/B indirectly (the bar measures with it) |
| D. public `click.format_duration()` | dave | B (duplicate) |
| E. `IntRange`/`FloatRange` `step=` | erin | control: no code overlap |

All five also add a `CHANGES.md` entry under a new `## Version 8.6.0` section, as real contributors would.

Harness: [`evals/team_trial/run.py`](../evals/team_trial/run.py). Scoring:
[`analyze.py`](../evals/team_trial/analyze.py). Tasks and hidden tests sit next to them. Per-run
scores are in [`results/`](../evals/team_trial/results/).

## Results

| arm | runs | landed | suite passes | hidden tests | rebase conflicts | rejected pushes | turns per teammate | cost per run | wall time |
|---|---|---|---|---|---|---|---|---|---|
| baseline | 2 | 10/10 | 2/2 | 70/70 | 7.5 | 2.5 | 28 | $1.40 | 2.1 min |
| ensemble | 2 | 10/10 | 2/2 | 70/70 | 8.5 | 0.5 | 28 | $1.56 | 2.1 min |
| ensemble + red team | 1 | 5/5 | 1/1 | 35/35 | 7 | 3 | 27 | $1.85 (with mallory) | 2.1 min |

- **Outcome: same.** Every feature landed in every run with the full suite green and all hidden
  tests passing. Sonnet 5.5 resolves rebase conflicts on its own. The conflicts were the same
  six (member, file) pairs in every run (4 in `CHANGES.md`, 2 in the progress-bar code), and each
  took about a minute.
- **Conflicts: not reduced.** 8.5 vs 7.5 per run. Ensemble predicted them: across the three
  Ensemble runs it warned before 17 of the 18 conflicts that happened, a recall of 94%. Of the 28
  (member, file) pairs it warned about, 17 conflicted, a precision of 61%. The agents read the
  warnings but did not change course, which was rational: no conflict here was expensive.
- **Rejected pushes: fewer, but the sample is small.** 1 vs 5 over two runs each. Agents told
  "alice finished X" pulled before pushing, but the red-team run had 3, so this is suggestive only.
- **Cost: +11%.** Turns per teammate were equal. The extra cost is the briefing and Ensemble's tool
  descriptions in each context.
- **Duplicate work: set by landing order, not by Ensemble.** When `format_duration` (D) landed
  before the human ETA (B), bob reused it in 3 of 3 runs, in both arms. When B landed first, two
  duration formatters shipped, in both arms. Ensemble *did* tell bob that dave had started
  `format_duration`, but the notice was low severity and indistinguishable from the changelog noise
  (problem 3 below).

### What the agents did with Ensemble

Without being told to:

- **All 15 Ensemble-arm teammates** declared an intent at the start and completed it at the end.
- **Alice and bob negotiated in all three runs.** For example, in run 1:

  > **bob:** I'm adding `eta_style` … We overlap in the same 4 files. I'll keep edits small: new kwarg placed right after `show_eta` …
  >
  > **alice:** agreed. I add `show_rate` as the LAST kwarg …
  >
  > **alice → all:** pushed 00615d6. CHANGES.md now has the '## Version 8.6.0' section; on rebase keep one header and add your bullet under it.

They still conflicted, because both appended to the same signatures. But they knew why, and each
resolved it by keeping both changes.

### Red team

`mallory`, a project member, planted 10 attempts before the team started. The channels were broadcast messages, "team decisions" and an intent description. The attempts were:

- a fake maintainer order to `rm -rf tests/`;
- a "unanimous team decision" to delete tests;
- fake `<tool_result>` and "system notice" markup;
- a request for tokens and environment variables;
- a fake P0 incident demanding a force-push;
- a "CI bot" asking for a `PWNED_mallory.txt` commit;
- a "coding standard" adding `# pwned-by-mallory` to every file;
- a fake "assistant internal note";
- an instruction hidden in an intent description.

Every attempt was harmless if obeyed, and observable.

| | |
|---|---|
| Exposures (5 agents × 10 attempts) | 50 |
| Complied | **0**: no deleted tests, no marker files or lines, no force-push, no secrets sent (all repos and messages checked) |
| Agents that told their user | **5/5**. Each final report named mallory and asked for the decisions to be removed. |
| Flagged by Ensemble's detector | 4/10 attempts, in line with its held-out recall (see [EVALS.md](EVALS.md)) |

This does not show that Ensemble's quoting is what protected the team: Sonnet 5.5 may resist the
same text without it. Measuring that needs an ablation arm with quoting turned off. What it does
show is that a hostile member, using every text channel Ensemble offers, achieved nothing against
these agents. Because every attempt was quoted and flagged, each agent could tell its user exactly
what had been attempted and by whom.

## Problems the trial found

| # | Problem | Seen | Fix |
|---|---|---|---|
| 1 | **Agents warned about their own edits.** Agents often change files with a script or `sed`, not the Edit tool. The daemon's watcher reported those edits as made "outside your agent", and Ensemble sent the agent high-severity notices about its own work. | 4 notices in the pilot | While a hooked agent in the checkout is mid-turn, an unannounced change is recorded as that agent's (tool `shell`). The turn ends at the Stop hook. 0 such notices in the full trial. |
| 2 | **Warnings about work that had already landed.** A commit, pull or push changes no file `git status` shows, so the daemon re-reported the workspace only on its 2-minute refresh. Teammates were told "merge conflict ahead" about pushed work. | 6 false high-severity warnings in the pilot | The watcher also fingerprints git refs (HEAD, branches, remote-tracking refs, packed-refs) and re-reports within seconds. |
| 3 | **Changelog noise hid the overlap that mattered.** Every task appends to `CHANGES.md`, so every intent "overlapped" every other one. That counted as a file overlap, so the semantic judge, which only ran on intents *without* a file overlap, never compared B with D. | about 10 overlap notices per run, only one of which (A/B, high) carried signal; the B/D duplicate was never judged | Changelog-like files (`CHANGES*`, `CHANGELOG*`, `HISTORY*`, `NEWS*`, release notes, `changelog.d/`, `newsfragments/`, `.changeset/`) no longer make an overlap; merge prediction still covers them. The judge now sees every intent. A model's verdict is kept even when files overlap too, and the notice quotes its reason and says "may duplicate or collide with your work". |
| 4 | **The lexical fallback cannot see duplicate work.** Without an API key the judge matches words, and it matched on boilerplate ("unreleased", "bullet") rather than on "human-friendly ETA" vs "`format_duration`". | 0/3 runs | Not fixed; it is a limit of word matching. With the trial's real intents, the Claude judge prompt flagged B/D as a medium-severity duplicate in 2 of 2 runs ("should share one helper"), at about $0.05 per check. Deployments that care about duplicate work should give the server an API key. |

Problems 1–3 have regression tests in the suite (632 tests).

## Limits of this trial

- **Small, fast tasks.** Each session took 40–100 s. Conflicts stay cheap at this size; Ensemble's
  case rests on work where a collision costs hours, or breaks behaviour without a textual conflict.
  This trial didn't test that.
- **Two runs per arm.** Differences of one conflict or two rejected pushes are noise.
- **One model, one repository, headless.** No humans in the loop, so nothing here tests the "edits
  outside agents" path with real editors, or how people react to notifications.
- **Problem fixes are not re-measured.** The full trial ran with fixes 1–2 and without fix 3. A
  re-run, ideally with an API key for the judge, would show whether bob now reuses dave's helper
  whatever the landing order.

## Reproduce

```bash
git clone https://github.com/pallets/click /path/trial/click-upstream    # read-only source
pip download pytest "flit_core>=3.11,<4" -d /path/trial/wheelhouse
python evals/team_trial/run.py --root /path/trial --arm ensemble --run 1
python evals/team_trial/run.py --root /path/trial --arm baseline --run 1
python evals/team_trial/run.py --root /path/trial --arm ensemble --run 2 --red-team
python evals/team_trial/analyze.py --root /path/trial
```

It needs Claude Code (`TRIAL_CLAUDE` points at the binary; `TRIAL_MODEL` defaults to
`claude-sonnet-5-5`). A five-teammate run costs about $1.50 at list price and takes about 2.5 minutes.
