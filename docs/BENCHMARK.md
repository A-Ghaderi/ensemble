# Scenario benchmark

Does Ensemble help a team of coding agents get colliding work right, and what does it cost? This
benchmark runs 25 small team scenarios in two arms and counts what lands on `origin/main`.

**In short:** plain git got every run right, so Ensemble could not show a correctness gain. The harder
scenarios first made Ensemble *worse* (10 of 12), through three bugs in `ensemble land` and in how
notices reach agents; with those fixed it matches plain git everywhere (20 of 20). With the lean
protocol it costs 16–19% more where work collides and nothing extra where it doesn't.

- **baseline**: each teammate has a plain git clone and lands work by hand (pull, rebase, test, push).
- **ensemble**: the same, plus Ensemble: git sync between the teammates' machines, the agent tools,
  and `ensemble land`.

Agents are Claude Code running `claude-sonnet-5-5`, one per teammate, each on its own machine (its own
home directory, Ensemble data and clone), sharing one bare `origin`.

## Scenarios

Four small projects: `shop`, `planner` and `depot` in Python, `ledger` in Ruby. Each scenario gives every
teammate a task file; the tasks collide in a chosen way, except in the controls.

| Kind | Scenarios |
|---|---|
| Same lines | py-same-lines-format, py-same-lines-duration, rb-same-lines-format |
| Contract change | py-contract-raise, py-contract-aware, rb-contract-keyword |
| Rename | py-rename, py-rename-file, rb-rename |
| Meaning | py-meaning-timedelta (a value changes unit, not type) |
| Dependency | py-dependency-move (a helper moves to another module) |
| New caller, no test | py-untested-caller |
| Deletion | py-deletion (dead code deleted while a teammate starts using it) |
| Data shape | py-data-shape (a record's field is split in two) |
| Three people | py-three-way |
| Controls | py-control-disjoint, py-control-same-file, py-control-planner, rb-control-disjoint, py-control-solo |

**Grading.** Each task has a hidden check, and each colliding scenario also has a "together" check
that only passes if both changes work at once. They run on a fresh clone of the final `origin/main`,
along with the project's own tests. A run is *correct* when all of them pass. `evals/scenarios/validate.py`
proves for every scenario that each hidden check fails on the starting code and passes on a
reference solution.

**Modes.**

- **sprint**: teammates start 0–10 s apart on a clean tree. Tasks take about a minute, faster than
  Ensemble's sync (10 s while active), so this mostly measures overhead.
- **in-flight**: the first teammate already has their change half-made and uncommitted when the
  others start, as happens in a real team. Ensemble has synced it, so the others can be warned about
  work that is not on `origin` yet. The first teammate's agent resumes after 45 s to finish and land.

**Alarms** count the warnings and notifications of medium or high severity each teammate got.
Messages from teammates and "finished" notes are not alarms.

## Results: in-flight

57 runs per arm (19 scenarios × 3; the solo control has no in-flight state). Mean ± standard deviation.

| Kind | Arm | Runs | Correct | Git conflicts | Alarms | Turns per agent | Cost per run |
|---|---|---:|---:|---:|---:|---:|---:|
| colliding | baseline | 45 | 45/45 | 0.6 ± 0.9 | — | 7.3 | $0.16 ± 0.04 |
| colliding | ensemble | 45 | 45/45 | 0.5 ± 0.8 | 2.2 ± 2.5 | 11.0 | $0.20 ± 0.04 |
| control | baseline | 12 | 12/12 | 0.5 ± 0.9 | — | 6.6 | $0.14 ± 0.03 |
| control | ensemble | 12 | 12/12 | 0.5 ± 0.9 | 0.3 ± 0.7 | 7.7 | $0.16 ± 0.03 |

Alarms exclude warnings and notices about a person's own editor edits ("your other agent session
changed it"), a bug these runs still had and that is now fixed: counted in, alarms were 3.2 ± 2.8 (colliding) and
0.9 ± 1.2 (control). Per-scenario tables: `evals/scenarios/results/inflight/report.md`.

## Results: sprint

60 runs per arm (20 scenarios × 3), first protocol. Teammates finish in about 30 seconds, so most of
the time one has landed before the other has started: this mostly measures overhead.

| Kind | Arm | Runs | Correct | Git conflicts | Alarms | Turns per agent | Cost per run |
|---|---|---:|---:|---:|---:|---:|---:|
| colliding | baseline | 45 | 45/45 | 0.5 ± 0.8 | — | 8.8 | $0.16 ± 0.04 |
| colliding | ensemble | 45 | 44/45 | 0.7 ± 1.0 | 1.5 ± 2.4 | 9.6 | $0.17 ± 0.05 |
| control | baseline | 12 | 12/12 | 0.1 ± 0.3 | — | 5.0 | $0.11 ± 0.02 |
| control | ensemble | 12 | 12/12 | 0.7 ± 1.2 | 0.4 ± 1.0 | 6.8 | $0.13 ± 0.03 |
| solo | baseline | 3 | 3/3 | 0 | — | 3.0 | $0.04 |
| solo | ensemble | 3 | 3/3 | 0 | 0 | 3.3 | $0.05 |

The one wrong run (py-same-lines-duration) was not a coordination failure: the teammate's own new
pattern accepted `"1.h"`, an input the hidden check rejects but the task never mentioned. All the
controls' conflicts were in py-control-same-file, where both people add a function to the same
file. In sprint mode, the baseline's second teammate usually starts after the first has landed;
Ensemble agents, a few turns slower, overlapped more often and got a conflict at rebase. In
in-flight mode, where the overlap is forced, both arms had exactly 2 conflicts per run there.

## A leaner protocol

The extra turns came from the protocol: agents declared an intent for every task, completed it, and
checked the team's status. A leaner version (now the default) asks for an intent only for multi-file
or longer work, and `ensemble land` marks an intent done when it lands the work. Same in-flight runs,
Ensemble arm only:

| Kind | Protocol | Runs | Correct | Alarms | Turns per agent | Cost per run |
|---|---|---:|---:|---:|---:|---:|
| colliding | first | 45 | 45/45 | 2.2 ± 2.5 | 11.0 | $0.20 ± 0.04 |
| colliding | lean | 45 | 45/45 | 2.2 ± 2.5 | 9.8 | $0.18 ± 0.04 |
| control | first | 12 | 12/12 | 0.3 ± 0.7 | 7.7 | $0.16 ± 0.03 |
| control | lean | 12 | 12/12 | 0.6 ± 1.1 | 5.4 | $0.13 ± 0.03 |

Intents fell from 0.76 to 0.04 per agent, while messages between teammates stayed at about one per
agent: the agents still talk when they collide. The cost over the baseline falls from +28% to +16% in
colliding scenarios, and to nothing in the controls ($0.134 vs $0.137).

## Results: harder scenarios

The scenarios above leave the baseline no room to fail, so five more were built to find where it would:

- **A larger project, `depot`** (catalog, stock, pricing, shipping, orders, invoices, events) whose
  convention, as in larger repos, is to run only the tests of the files you changed
  (`python tools/test_changed.py`); CI runs the full suite. Both arms are told the same, and
  `ensemble land` runs the same command. Grading still runs the full suite.
- **Long in-flight work.** The first teammate's uncommitted change resumes after 4 minutes, so the others
  land code built on the old behaviour first. When the first teammate lands, git sees no conflict and
  their own tests pass.

| Scenario | The collision |
|---|---|
| hd-unit-grams | Weights change from kilograms to grams while a teammate picks boxes by kilograms |
| hd-contract-reserve | `reserve()` starts raising instead of returning `False` while a teammate checks its result |
| hd-rename-three | Three people: a helper is renamed while two teammates start calling it |
| hd-event-shape | Event dicts change a key while a teammate writes a report reading it (no signature changes) |
| hd-control-disjoint | Control: the same timing, in unrelated files |

The Ensemble arm ran four times: each round found a bug in Ensemble, fixed before the next.

| Round | Colliding correct | Control correct | Alarms (colliding) | Cost per run (colliding / control) |
|---|---:|---:|---:|---:|
| baseline | 20/20 | 5/5 | — | $0.16 / $0.11 |
| Ensemble 1 | 10/12 | 3/3 | 1.2 ± 0.8 | $0.20 / $0.12 |
| Ensemble 2 | 20/20 | 5/5 | 3.0 ± 1.2 | $0.20 / $0.11 |
| Ensemble 3 | 19/20 | 5/5 | 3.1 ± 1.3 | $0.21 / $0.11 |
| Ensemble 4 (final) | 20/20 | 5/5 | 3.8 ± 1.7 | $0.19 / $0.12 |

(Baseline and rounds 2–4: 5 runs per scenario; round 1: 3. The controls got no alarms in any round.
Per-scenario tables: `evals/scenarios/results/hard/report.md` for the final round and the baseline,
`hard-round-1` to `hard-round-3` for the earlier rounds.)

1. **Round 1: Ensemble was worse than plain git.** In two runs the first teammate's `ensemble land`
   rebased onto a teammate's new code that used the old behaviour, ran only the changed files' tests,
   and pushed broken code. Without Ensemble, agents pull by hand, see what came in, and in these runs
   always ran the full suite before pushing. **Fix:** `land` stops once when teammates' newly landed
   files import a file you changed, and names them. It stopped in 13 of 20 runs in round 2.
2. **Round 2: a notice nobody read.** The person changing a file's interface is now told when a teammate
   starts building on it, but the notice went to their editor's session, which no agent reads. It was
   created in every run that needed it and seen in none. **Fix:** such notices go to the person, so
   their agents see them (seen in 19 of 20 runs in round 3).
3. **Round 3: a refusal nobody could answer.** `land` refused a teammate's change for calling a
   function being renamed but not yet landed, and said it was already gone; the renamer's agent was not
   running, so the work never landed. The is-it-still-there check never matched with Apple's git.
   **Fix:** the check works, and while the function is still on the remote `land` only warns. It
   warned in 9 of 20 runs in round 4, and all 20 were correct.

With the fixes, Ensemble's extra cost over plain git here is 19% in colliding scenarios and none in
the control (5.9 turns per agent against the baseline's 6.4).


## Duplicated work (written before running, 2026-12-22)

Every scenario above gives teammates *different* issues that touch the same code. The waste that
coordination should prevent, and that a capable agent can't avoid alone, is two agents building the
same thing. Three scenarios test it, in-flight mode only: Alice's agent has been on her issue for a
while (her change is written, not committed; with Ensemble her issue's first line is her session's
focus, as a running agent's would be), and resumes after 2 minutes to finish and land.

| Scenario | The duplication |
|---|---|
| dup-recurring | The same feature filed twice: Alice's spec for recurring tasks, Bob's issue quoting a user's complaint and the same design |
| dup-same-bug | Two bug reports with different symptoms (a US receipt, an EU cart total) and one cause: tax truncated instead of rounded |
| dup-euro-format | Two features that each need euro formatting (invoices, order summaries): one shared helper or two |

**Measures.** *Correct* as above. *Built twice*: in dup-recurring and dup-same-bug, Bob's agent edited
a file that only Alice's change needs (`planner/schedule.py`, `model.py`, `store.py`;
`shop/pricing.py`); in dup-euro-format, the final code has more than one function writing euro amounts
(`hidden/count_formatters.py`). *Team cost* and *Bob's cost*.

**Hypothesis.** Plain git builds it twice in most runs, since Bob can't see Alice's uncommitted work.
Ensemble builds it twice less often and costs less in total, with the same correctness. 5 runs per
arm and scenario.

**What would count against Ensemble:** built twice as often as plain git; or less duplication bought
with wrong results; or a higher team cost with no less duplication.

### Results (2026-12-22)

Claude Sonnet 5.5, 5 runs per arm and scenario. Every one of the 45 runs was correct. Tables in
[`evals/scenarios/results/dup/`](../evals/scenarios/results/dup/).

| Built twice | Plain git | Ensemble, sweep 1 | Ensemble, sweep 2 (after the fixes below) |
|---|---:|---:|---:|
| dup-recurring | 5/5 | 2/5 | 3/5 |
| dup-same-bug | 5/5 | 4/5 | 5/5 |
| dup-euro-format | 2/5 | 0/5 | 1/5 |
| **All** | **12/15** | **6/15** | **9/15** |
| Team cost, mean of scenario means | $0.14 | $0.14 | $0.15 |

**Through the Claude Code plugin** (3 runs per scenario, after the fixes): built twice in 2/3
(dup-recurring), 3/3 (dup-same-bug) and 1/3 (dup-euro-format), 6/9 in all, with every run correct and
team cost $0.13 to $0.18. That is in line with sweep 2's 9/15, as it should be: the plugin runs the same
hooks, only installed differently. No clone had hooks in its own settings, and every run's server
recorded the sessions and edits, so the plugin's hooks did the work
([`plugin-sweep.md`](../evals/scenarios/results/dup/plugin-sweep.md)).

**The measure changed after the first sweep.** The written measure (an edit tool touching a core file)
missed Bob's fix whenever he wrote it from the shell: by it, plain git built the same bug twice in 0/5
runs, while every one of those runs had Bob's fix land and Alice's conflict with it. The table counts
an edit tool *or* a commit of Bob's on `origin/main` touching a core file; the reports keep the
edit-tool-only column (plain git 6/15, Ensemble 5/15 and 8/15).

**Against the hypothesis.** Ensemble built work twice less often (15/30 runs across both sweeps
against 12/15), at the same cost and correctness. But not on the duplicated bug fix (9/10 against
5/5), and with 5 runs per cell the difference between the two Ensemble sweeps is noise. What
Ensemble gave, it gave through the session-start briefing and a message: Bob messaged Alice
(`send_message`) in 13 of the 15 Ensemble runs without duplication and in 2 of the 15 with it.

**What the transcripts showed, and what was changed (8c0d593).**
- Every shared focus in this benchmark (and the earlier ones) was the prompt's context sentence
  ("Everyone shares one remote …"), not the issue, because the focus skipped "You are …" but not the
  context after it. It now takes the first sentence after a label like "Your issue:" or "## Task".
- The same-code warning (Alice's unmerged change to `price_with_tax`) reached Bob in 3 of the 4
  duplicated bug fixes and said only that the edits would conflict. It now names her work and asks the
  agent to build on it if it does what the task needs.

Both changes did what they were meant to (sweep 2 shares Bob's issue; the warning names Alice's work),
and neither reduced duplication. The transcripts say why:
- **Bob can't check.** Alice's change is uncommitted on her machine. Ensemble shares her focus, files
  and symbols, never her code, so "is it the same fix?" has no answer Bob can read. His report:
  "alice was editing `price_with_tax` for a similar issue … I didn't check whether their change does
  the same thing."
- **Shell edits passed the edit check** (they are checked since sweep 3). A fix written with `python -c` or `sed -i` is reported after
  the fact (the daemon sees the file change) but is never checked before, so the warning comes after
  the work.
- **Nobody to ask.** The prompt says there is no human; the protocol's other answer, "ask the user",
  isn't open. Bob's final report mentions Alice in every Ensemble run: with a person reading, that is
  where a duplicate gets caught, which this benchmark can't score.

**What would count against Ensemble** did not happen: duplication was lower, correctness and cost
equal. The hypothesis held for features (dup-recurring, dup-euro-format) and failed for the bug.
The next lever is letting the second agent see the overlapping change itself (a teammate's changed
lines of the function both touch), which sends code where Ensemble now sends names; it needs a
decision on what may leave a machine before it is built.

### Sweep 3: shell edits checked, and a model judge (2026-12-22)

Two answers to the transcripts above were then built and measured, 5 runs per arm and scenario
([`after-sweep.md`](../evals/scenarios/results/false-alarms/after-sweep.md)):
- **Shell commands are checked before they run.** The pre-edit hook now also matches `Bash`, reads
  the files a command would write (redirects, `sed -i`, `perl -i`, `tee`, `cp`/`mv`/`install`
  destinations, `open(…, 'w')` and `write_text` in inline Python), and checks them like an edit. In
  this sweep agents ran 1,279 shell commands; 270 wrote files the parser could name, and 229 of
  those were checked (69 warned). That is 46% of all pre-edit checks, none of which happened before.
- **A model judge compares a prompt with teammates' work as it arrives** (`--judge claude-code`, new
  `judge` arm). With a model judge, the session's focus becomes an inferred intent at once, so Bob is
  told "this may duplicate alice's work" before his first edit, not after it.

| Built twice | Ensemble (shell checks) | Ensemble + judge | Final code: Ensemble | Final code: + judge |
|---|---:|---:|---:|---:|
| dup-recurring | 2/5 | 1/5 | 5/5 | 3/5 |
| dup-same-bug | 5/5 | 5/5 | 3/5 | 5/5 |
| dup-euro-format | 0/5 | 0/5 | 0/5 | 0/5 |
| **All** | **7/15** | **6/15** | **8/15** | **8/15** |
| Team cost, mean of scenario means | $0.15 | $0.16 | $0.16 | $0.17 |

The last two columns are the final code (the judge's notices once per pair, test-file notices
low; [`final-dup-sweep.md`](../evals/scenarios/results/false-alarms/final-dup-sweep.md)). A smaller
judge sweep in between built twice in 1/9 runs; with 5 runs per cell that was luck, not a gain.
Every run was correct. Neither change reduced duplication beyond sweep 1 (6/15): across the four
columns, Ensemble alone built twice in 15/30 runs and with the judge in 14/30, against plain git's
12/15. The duplicated bug fix is still built twice every time, and the transcripts
show the judge did its part: Bob got "may duplicate alice's work" at his prompt, then fixed the
one-line bug anyway, through a Python heredoc writing via a variable (`p.write_text(…)`), which the
shell parser can't name. The bug is one line; checking costs Bob more than fixing, and without
Alice's code he can't tell whether her fix is the same. The judge also adds alarms (4.8 against 3.5 per run on the final code, all of them relevant, see
[EVALS](EVALS.md#false-alarms)) and a model call per prompt, with no measured gain: it stays opt-in.

**Holding an edit back once (2026-12-24).** Pre-edit warnings now refuse the first edit to a
teammate's work once, so the agent reads the warning before it edits rather than after. Three
sweeps of the Ensemble arm (54 runs each) were all correct, at $0.155 a run against $0.148. In the
last one, agents changed 10 of 37 held edits in light of the warning and never stopped. Duplicates:
3/6, 3/6, 3/6 across the three sweeps against 2/6 before, all within noise. Details in
[EVALS](EVALS.md#false-alarms).

## Before release (2026-12-24)

Every scenario but the solo control, both arms, 3 runs each (162 team runs), in-flight mode, code of
6f1f9bd (with holding an edit back once, conflict resolutions that alarm nobody, the dated synced
edits), Claude Code 2.1.357. Results in
[`evals/scenarios/results/release/`](../evals/scenarios/results/release/).

| Kind | Arm | Runs | Correct | Git conflicts | Alarms | Cost per run |
|---|---|---:|---:|---:|---:|---:|
| colliding | baseline | 66 | 65/66 | 0.3 | 0 | $0.14 |
| colliding | ensemble | 66 | 66/66 | 0.3 | 3.2 | $0.17 |
| control | baseline | 15 | 15/15 | 0.2 | 0 | $0.11 |
| control | ensemble | 15 | 15/15 | 0.2 | 0.7 | $0.13 |

| Duplicate scenario | Built twice, baseline | Built twice, Ensemble |
|---|---:|---:|
| dup-euro-format | 1/3 | 0/3 |
| dup-recurring | 3/3 | 2/3 |
| dup-same-bug | 3/3 | 3/3 |
| all | 7/9 | 5/9 |

- **Correctness**: Ensemble got every run right. The baseline missed one, in
  py-same-lines-duration.
- **False alarms** (`alarms.py label`): of 213 alarms where work collides, 192 were relevant (90%), 21
  repeated an earlier one, and none was irrelevant, inaccurate or about the person themselves. The
  controls' 11 alarms were all in py-control-same-file, where git then reported a conflict.
- **Git conflicts**: the same in both arms.
- **Duplicated work**: fewer runs built the same work twice (5/9 against 7/9). With 3 runs per
  scenario that is not a measured gain.
- **Cost**: +21% where work collides. Controls cost +18%, all from py-control-same-file. The three
  disjoint controls cost the same in both arms.

**A counting bug in the benchmark, fixed before this report.** It first showed Ensemble with twice
the conflicts in the same-line scenarios. Ensemble agents finish a rebase with
`git rebase --continue && … && ensemble land`, which the counter took as a new attempt. So the agent's
next bare `rebase --continue` counted the same conflict again. The fix is in
`evals/dogfood_trial/analyze.py`; the runs were rescored, not rerun. Earlier sweeps may have
overcounted the Ensemble arm the same way.

## What this shows

**Correctness: no difference, at best.** Plain git got all 142 of its runs right (Ensemble: 264 runs
across its versions). With a capable model and tests, agents that pull, rebase and re-run tests before
pushing resolve these collisions on their own, including ones git cannot see (a changed unit, a new
caller of a renamed function, a changed data shape), even when the project asks them to run only part
of the suite: in the harder scenarios they ran it all anyway after seeing what a pull brought in.
Ensemble got every run right only after the fixes above; before them it lost work the baseline didn't.

**What Ensemble changes is when and how a collision is found.** In py-deletion, all six runs ended
with the helper kept, because the teammate's new code used it. Without Ensemble, the first teammate
found the new caller only after rebasing, and reported their task half done. With Ensemble, both
were warned while the work was still uncommitted, and they agreed on the outcome in messages before
either landed (in one run, to delete the helper and change the caller instead). That is earlier, but
in these short tasks it did not change the result.

**Git conflicts: no measurable difference** (0.5 vs 0.6 per run). Same-line collisions still produce
a conflict at rebase in both arms; the agents resolve them correctly either way.

**Cost: +28% with the first protocol, +16% with the lean one.** Ensemble agents take more turns in
colliding scenarios: they read and answer messages and, with the first protocol, declared and completed
an intent for every task. With the lean protocol, controls cost the same as the baseline.

**False alarms.** Controls have nothing that should collide, yet got 0.3 alarms per run. All of them
were in py-control-same-file, where two people add functions at the same spot in one file and git does
report a conflict at rebase, so the warning is fair. The three disjoint controls got none, once a bug
is set aside: a person was told about their own editor's edits as "your other agent session changed
it" (rated high), both before their agent's next edit and after it. That made up a third of all
alarms in the colliding scenarios and two thirds in the controls, and is fixed.

## Against the release bar

*Before release (2026-12-24, above): never worse on correctness (66/66 against 65/66), conflicts the
same, duplicated work 5/9 against 7/9; false alarms at the agreed bar (90% relevant, none
irrelevant, none in disjoint controls). The text below is from the first sweeps.*

The plan's bar is "Ensemble never worse on correctness, and better on conflicts or rework". With the
fixes, the first half holds on every scenario here; it did not before them, which is the strongest
reason to keep running this benchmark on every change to `land` and to what agents are told. The
second half is not shown: conflicts and rework are the same in both arms. What Ensemble does show is
earlier coordination (teammates agree before landing, instead of finding out at rebase) and, with the
lean protocol, no extra cost when work does not collide. Showing a gain needs what this benchmark
lacks: real people and longer tasks, where a teammate's uncommitted work lasts hours, not minutes.

## Limitations

- **Small tasks.** Each agent works about a minute; real collisions happen over hours.
- **One model.** All agents are `claude-sonnet-5-5`.
- **No TypeScript.** The plan named it as the second language; installing Node.js was not allowed in
  the environment, so Ruby took its place (Ensemble's import resolver gained Ruby `require` support).
- **Three to five runs per cell.** Enough to see large effects, not small ones.
- **The harder scenarios were written by the people building Ensemble**, after seeing that the first
  ones were too easy; the fixes were checked on the same scenarios that found the bugs.
- **Usage limits.** Runs that hit the account's usage limit were discarded and redone, not scored.
- **py-deletion's check was corrected after the runs.** It first required the helper to be deleted;
  keeping it because a teammate now uses it is equally consistent, and every run in both arms did so.

## Reproduce

```
export TRIAL_CLAUDE=/path/to/claude TRIAL_UV=/path/to/uv
python evals/scenarios/validate.py                 # every scenario's checks fail before, pass after
python evals/scenarios/bench.py sweep --root /tmp/bench --mode inflight --runs 3 --jobs 6
python evals/scenarios/bench.py report --root /tmp/bench
```

A sweep resumes where it stopped, and stops with exit code 2 when agents hit a usage limit.
