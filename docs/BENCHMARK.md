# Scenario benchmark

Does Ensemble help a team of coding agents get colliding work right, and what does it cost? This
benchmark runs 20 small team scenarios in two arms and counts what lands on `origin/main`.

- **baseline**: each teammate has a plain git clone and lands work by hand (pull, rebase, test, push).
- **ensemble**: the same, plus Ensemble: git sync between the teammates' machines, the agent tools,
  and `ensemble land`.

Agents are Claude Code running `claude-sonnet-5-5`, one per teammate, each on its own machine (its own
home directory, Ensemble data and clone), sharing one bare `origin`.

## Scenarios

Three small projects: `shop` and `planner` in Python, `ledger` in Ruby. Each scenario gives every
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

<!-- HARD -->

## What this shows

**Correctness: no difference.** Both arms got every run right. With a capable model, small
tasks and a good test suite, agents that pull, rebase and re-run tests before pushing resolve these
collisions on their own, including the semantic ones git cannot see (a changed unit, a new caller of a
renamed function). This benchmark cannot show a correctness gain because the baseline leaves no room.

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

The plan's bar is "Ensemble never worse on correctness, and better on conflicts or rework". The first
half holds; the second is not shown by this benchmark. Before release, the benchmark needs scenarios
where the baseline fails: longer tasks, teammates working for longer before landing, weaker or
missing tests, and more people.

## Limitations

- **Small tasks.** Each agent works about a minute; real collisions happen over hours.
- **One model.** All agents are `claude-sonnet-5-5`.
- **No TypeScript.** The plan named it as the second language; installing Node.js was not allowed in
  the environment, so Ruby took its place (Ensemble's import resolver gained Ruby `require` support).
- **Three runs per cell.** Enough to see large effects, not small ones.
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
