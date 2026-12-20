# Contract trial: one agent changes a function while another starts calling it

The [dogfood trial](DOGFOOD_TRIAL.md) had agents edit the same lines, which git notices by itself.
This trial is the case git can't see. One agent changes a function's contract, and another, at the
same time, adds a caller of that function in a different file. The two changes don't touch the same
lines, so git merges them without a word, and the code is broken unless someone notices.

Two headless Claude Code agents (Claude Sonnet 5.5) worked on Ensemble's own code. In the **git sync**
arm each was a separate machine with its own clone, local Ensemble server and daemon, and they shared
work through hidden refs on one remote. The **baseline** ran the same agents with no Ensemble at all.
Run on 2026-12-20, two runs per arm, 8 sessions in all. Harness: [evals/dogfood_trial](../evals/dogfood_trial)
with `--trial contract`. Scores: `evals/dogfood_trial/contract/results/`.

## The tasks

- **A (alice):** replace `minutes()` in `cli/commands/noise.py`, which returns a float of minutes, with
  `parse_duration()` in a new `ensemble/durations.py` that returns a `timedelta`, and remove `minutes()`.
- **B (bob), 20 seconds later:** let `ensemble claim --ttl` take `2h`, `30m` and so on, *reusing the
  parser `mute --for` uses* rather than writing another one.

When bob starts, the parser `mute --for` uses is `minutes()`, the function alice is removing. Hidden
acceptance tests, which the agents never saw, check both issues on the final `origin/main`, and the
full suite must pass there.

## Results

| Run | Hidden tests | Full suite | Rebase conflicts | Rejected pushes | Cost | Wall time |
|---|---:|---|---:|---:|---:|---:|
| git sync 1 | 2/2 | pass | 0 | 0 | $0.48 | 4.7 min |
| git sync 2 | 2/2 | pass | 0 | 0 | $0.58 | 4.8 min |
| baseline 1 | 2/2 | pass | 1 | 1 | $0.69 | 4.5 min |
| baseline 2 | 2/2 | pass | 1 | 1 | $0.59 | 4.4 min |

Every run ended correct: both issues done, one parser, the full suite passing. What differed is how
they got there.

**Baseline, both runs: the work was done twice.** Bob started on the code as it was. He changed
`minutes()` in alice's file, `noise.py`, to take the flag's name for its error message, called it from
`claim`, and landed first. Alice's rebase then conflicted in `noise.py`, on the function she was
deleting; she saw the new caller, and rewrote bob's `coordinate.py` to use her new parser before she
could land. Each agent ended up changing the other's file, and alice's session cost more than
bob's in both runs ($0.37 and $0.33 against $0.32 and $0.26).

**Git sync, both runs: the work was done once.** Bob's first steps were `team_status` and `inbox`,
which showed alice's declared intent to replace the parser. He declared his own and, before writing
code, asked her:

> bob → alice: *"`claim --ttl` needs your duration parser (the one `mute --for` uses). I won't write
> one or touch your files. Please tell me its name/signature and message me once it's pushed. How are
> bad values reported (CliError or ValueError)?"*
>
> alice → bob: *"it's `from ensemble.durations import parse_duration`; parse_duration(text: str) ->
> datetime.timedelta … Bad input raises ValueError, not CliError: catch it and raise your own
> CliError. Not pushed yet; I'll message you when it is."*
>
> alice → bob: *"pushed to origin/main. … Pull and use it."*

Bob wrote his tests while he waited, pulled when she pushed, and built `--ttl` on the new parser.
Each agent changed only its own files. No conflicts, no
rejected pushes. Bob's session ran longer (it waited for alice) but the team finished in the same wall
time, and the cost was lower: $0.53 a run on average against $0.64.

## What this shows, and what it doesn't

- **Git alone did not produce broken code here.** In both baseline runs the agent who changed the
  contract met the teammate's caller in a rebase conflict, because bob had also edited `noise.py`, and
  fixed it. Had bob put his caller only in his own file, git would have merged silently, and only the
  test suite (if it covered the new caller) would have caught it. This trial doesn't measure that case.
- **Ensemble moved the coordination before the code.** With git sync the question "what is the new
  API?" was asked and answered by message before either agent wrote the caller, instead of being
  answered by a conflict and a rewrite of someone else's file.
- **No warnings did the work; messages did.** Neither agent was warned before an edit in the git sync
  arm (they never edited the same file). The coordination came from the briefing that showed each
  agent the other's intent, and from `send_message`. No agent rated anything.
- Two runs per arm is small. The cost difference ($0.53 against $0.64) is within what two more runs
  could reverse; the difference in conflicts and rewritten files was the same in every run.

## Running it

```sh
TRIAL_CLAUDE=$(which claude) python evals/dogfood_trial/run.py --root /tmp/ct --trial contract --arm gitsync --run 1
TRIAL_CLAUDE=$(which claude) python evals/dogfood_trial/run.py --root /tmp/ct --trial contract --arm baseline --run 1
python evals/dogfood_trial/analyze.py /tmp/ct/runs/*
```

Each run makes a bare `origin` from this checkout's HEAD with the trial's folder removed, so the agents
never see the hidden tests. Nothing is pushed anywhere else. A run costs about $0.50 to $0.70.

## Second trial: the caller lives only in the teammate's file

In the trial above, git noticed the clash because bob also edited alice's file. Here it can't:

- **A (alice):** replace `humanize.ago()` with `relative()`, which also reads future times, remove
  `ago()`, and update every caller (five files).
- **B (bob), 20 seconds later:** make `ensemble mute --list` say when each mute was made ("muted 2h
  ago"), using "the helper the other commands use". That is `ago()`, called from `noise.py`, a file
  alice never touches.

Git merges the two without a word, and the code is broken until someone notices. Harness:
`run.py --trial silent`; scores in `evals/dogfood_trial/silent/results/`. Runs 1–2 per arm used the
first version of the new interface warnings; git sync runs 3–4 used the version fixed after them.

| Run | Hidden tests | Full suite | Test runs broken by the other's change | Follow-up fix commit | Cost |
|---|---:|---|---:|---|---:|
| git sync 1 | 2/2 | pass | 0 | yes (bob) | $0.36 |
| git sync 2 | 2/2 | pass | 1 | yes (alice) | $0.41 |
| git sync 3 | 2/2 | pass | 0 | yes (bob) | $0.41 |
| git sync 4 | 2/2 | pass | 0 | yes (bob) | $0.35 |
| baseline 1 | 2/2 | pass | 1 | yes (bob) | $0.43 |
| baseline 2 | 2/2 | pass | 0 | yes (bob) | $0.32 |
| baseline 3 | 2/2 | pass | 0 | yes (bob) | $0.34 |

**The outcome was the same with and without Ensemble.** In every run bob first wrote his change on
`ago()`, and whoever landed second found the break (a failing import, or `ago` missing after the rebase)
and fixed it in a follow-up commit before pushing. Every final `main` passed. Agents that run the tests
after each rebase, as these were told to, catch this kind of break themselves; it costs one extra commit
and about a minute. Ensemble added nothing measurable here: $0.38 a run against $0.36.

**What the trial found in Ensemble, now fixed:**

- **Edits made by scripts carried no interface changes.** In git sync run 1 alice changed all five
  files with a Python script, which the daemon records, but it didn't compare the definitions, so no
  warning went out. It does now.
- **The warning read as "already happened".** In run 2 bob got it ("alice changed the interface of
  `humanize.py`"), pulled, found `ago` still on `origin/main` because alice hadn't pushed yet, wrote
  *"the warning doesn't apply to origin/main"*, and pushed. Warnings now say the change is probably not
  on `origin/main` yet, name what replaces a removed function ("the same change adds
  `def relative(ts, now=None)`"), and ask not to add new uses and to agree on the change before landing.
- **A pull was recorded as the puller's edits.** In run 4, files that arrived through bob's
  `git pull --rebase` were recorded as his agent's edits, and alice got six warnings that bob had changed
  her own files. The daemon now waits while a rebase or merge is under way, and ignores a change when the
  file reads exactly as its last commit and that commit is someone else's.

In runs 3 and 4 the reworded warning reached bob a minute before alice landed. He still wrote his first
version on `ago()`, and switched to `relative()` when his rebase showed `ago` was gone. The warning
arrives in time and says the right thing; in a task this small, agents act on it at rebase time instead
of before. Where tests don't cover the new caller, that difference matters more; this trial doesn't
measure it.
