# `ensemble land` trial

Three agents (Claude Sonnet 5.5, Claude Code) work at once on the three overlapping tasks of the first
dogfood trial (`evals/dogfood_trial/tasks`), each in its own clone with one shared remote. The `land`
arm is git sync with `ensemble land`: one machine saves the team's test command
(`ensemble land --test ... --save`) and the agents are told to land with it. The `gitsync` and `baseline`
arms land by hand (`git pull --rebase`, tests, `git push`). Scores in [`evals/dogfood_trial/land/results`](../evals/dogfood_trial/land/results);
`evals/dogfood_trial/analyze.py` computes them.

| Run | Tasks passing | Suite | Rebase conflicts | Rejected pushes | `land` stopped on tests | Landed with `land` | Cost USD | Wall min |
|---|---:|---|---:|---:|---:|---:|---:|---:|
| land-1 | 2/3 | pass | 0 | 0 | 3 | 2 | 0.36 | 10.2 |
| land-2 | 3/3 | pass | 4 | 0 | 3 | 3 | 0.64 | 11.9 |
| land-3 | 3/3 | pass | 2 | 0 | 0 | 3 | 0.51 | 11.0 |
| gitsync-1 | 3/3 | pass | 3 | 0 | 0 | 0 | 0.49 | 10.3 |
| baseline-1 | 3/3 | pass | 2 | 0 | 0 | 0 | 0.46 | 9.7 |

Conflicts count every stop of a rebase, including ones the agent hid by piping the output through
`tail` (seen as a `git rebase --continue`), at most one per attempt to sync.

## What happened

- **Agents used it.** Every agent in the `land` arm landed with `ensemble land`, and none pushed by hand.
  It waited for a teammate's turn 5 times ("Waiting for alice to finish landing"), and on a conflict the
  agents resolved, continued the rebase and ran it again, as it says.
- **It stopped one real break.** In land-2, carol's change passed its tests alone; rebased on alice's,
  a test failed, and `land` pushed nothing. Carol fixed it and landed.
- **A flaky test cost a task.** Five of the six test stops were one test in the daemon suite that failed
  only under load (15 agents running suites at once). In land-1 bob stopped, correctly, and task B never
  landed; in land-2 bob landed with that test deselected. Without `land`, agents ran the tests too but
  pushed anyway. The flake is fixed (the daemon's outbox now counts the task it is sending, so a test,
  and a daemon shutting down, waits for it), and a test failure now says what to do when it isn't yours.
- **It can outlast a tool timeout.** Waiting plus the full suite took over two minutes once; Claude Code
  moved the command to the background and it landed. The protocol now asks for a long timeout.
- **No difference in conflicts or cost.** Conflicts come from the overlapping tasks; `land` serializes
  landing, it doesn't prevent them. Cost is within the spread between runs.

## What it shows, and doesn't

Five runs on one task set: `land` works end to end with real agents, which follow it, wait their turn
and don't push past failing tests. It doesn't yet show fewer breaks reaching main: in these runs none
reached main in any arm. The scenario benchmark (plan item 2) is where that gets measured, with more
runs and tasks built so that a change passes alone and breaks only together.
