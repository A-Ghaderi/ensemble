# Dogfood trial: three agents change Ensemble's own code at once

Three headless Claude Code agents (Claude Sonnet 5.5) worked in parallel on Ensemble's own code. They
coordinated through **git sync**, with no server: each agent was a separate "machine" with its own
clone, local Ensemble server and daemon, and they shared work through hidden refs on one remote. The
baseline ran the same agents with no Ensemble at all. Run on 2026-12-20, two runs per arm, 12 sessions
in all. Harness: [evals/dogfood_trial](../evals/dogfood_trial). Scores: `evals/dogfood_trial/results/`.

## The tasks

The three issues were chosen to collide, as real work on one module does:

- **A (alice):** `ensemble mute --for` takes weeks, and the CLI refuses more than 30 days.
- **B (bob):** one shared `parse_duration()` in `humanize.py`, used by `mute --for` and `claim --ttl`.
- **C (carol):** `ensemble mute` shows the clock time a mute ends.

A and B rewrite the same function. Done naively, A writes its own week parsing and B's shared parser
makes it redundant. All three change the same file. Each agent had to land its change on `origin/main`
itself. Hidden acceptance tests, which the agents never saw, scored the result.

## Results

| Run | Hidden tests | Full suite | Rebase conflicts | Rejected pushes | Cost | Wall time |
|---|---:|---|---:|---:|---:|---:|
| git sync 1 | 3/3 | pass | 2 | 1 | $0.76 | 5.3 min |
| git sync 2 | 3/3 | pass | 2 | 0 | $0.77 | 4.1 min |
| baseline 1 | 3/3 | pass | 3 | 3 | $0.64 | 4.8 min |
| baseline 2 | 3/3 | pass | 3 | 2 | $0.83 | 4.9 min |

- **Same outcome:** every run landed all three changes, and the hidden tests and full suite passed. In
  all four runs the final code has one shared parser with the 30-day check on top.
- **Less churn with Ensemble:** 4 rebase conflicts and 1 rejected push across the git sync runs,
  against 6 and 5 in the baseline.
- **Same cost and time:** $0.77 against $0.74 a run on average, and 4.7 against 4.9 minutes.

These tasks were small enough that agents without Ensemble also recovered: they read the conflict,
saw the teammate's shared parser and rebuilt on it. Two runs per arm can't show a cost or time
difference. They do show that Ensemble's overhead didn't make a team of agents slower or more
expensive.

## What the agents did with Ensemble

Every agent declared its intent, finished it with `complete_intent`, and sent its teammates 1 to 3
messages. The messages did what a good teammate would:

- bob to alice, before either had landed: *"my issue adds humanize.parse_duration … So weeks come
  free: please don't add your own unit parsing. Put your 30-day limit at the call site or in
  minutes() after the parse."*
- bob to alice, after landing first: *"the merge is on your side. In noise.py: drop UNITS and your
  'w' entry; minutes() is now `try: parse_duration(text)/60 …`. Keep your limit after it."*
- carol to bob: *"I pushed 165b059 … When you rebase, keep `import time`, `ends(ts, now)` … alongside
  your parse_duration change."*

Each agent was warned 0 to 2 times before an edit. Each received 5 to 11 notifications: teammates'
edits that affected its work, overlapping intents, predicted merge conflicts, and messages.

## What the trial found, and what changed

- **A new session didn't see its teammates yet. Fixed.** In run 1, bob's session started 16 seconds
  after alice's and was briefed *"Nobody else is active"*. His daemon only starts with the session,
  so it hadn't fetched yet. Now session start runs one git sync round before the briefing. That round
  publishes the new session and fetches teammates' work, and it is bounded to a few seconds. In run 2,
  carol's briefing listed both teammates and their declared work from the start. (Run 1 is before the
  fix, run 2 after.)
- **No agent rated a warning.** None of the 12 sessions used `rate_warning`, though each warning says
  how. Agents finish their task and don't stop to give feedback. Ratings will come from people
  (`ensemble feedback`) or need a better prompt. Auto-quiet depends on ratings, so it stays inactive
  until someone rates.
- **A session's focus is the start of its prompt.** In headless runs, the prompt begins with the role
  ("You are bob, one of 3 developers …"), so teammates saw that instead of the task. Interactive
  prompts are usually the task itself, so this matters mostly for scripted agents.

## Limits

- Two runs per arm, small tasks of a few minutes each, and one model.
- All machines were on one computer, with a local bare repository as the remote. Git sync over a
  hosted remote adds network time to each round.
- Cost and token counts come from Claude Code's own usage report.
