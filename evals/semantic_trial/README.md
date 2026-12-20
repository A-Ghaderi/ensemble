# Semantic-conflict trial

Six headless Claude Code teammates change one Click checkout at once. They work in three pairs whose
tasks touch different files but need the same code or decide the same behaviour:

| Pair | First | Second (starts 5 s later) | Shared piece |
|---|---|---|---|
| S | alice: `click.Path(max_size=)` | bob: progress bar `unit="bytes"` | a byte-size formatter (same spec in both tasks) |
| D | carol: progress bar `show_elapsed` | dave: `click.Duration` with `max` | a compact duration formatter (same spec) |
| C | erin: respect `NO_COLOR` | frank: respect `FORCE_COLOR` | the color decision; neither task says which wins when both are set |

The harness is the team trial's (`evals/team_trial/run.py --suite evals/semantic_trial`). In the
ensemble arm, the server's semantic judge runs through the Claude Code CLI (`--judge claude-code`).

- `team.json`: teammate → task, start offset, pair (partners 5 s apart); `team-staggered.json`: partners
  2.5 min apart (`--team team-staggered.json`)
- `tasks/`: what each teammate is asked
- `hidden_tests/`: acceptance tests, never shown to the agents. They fail on Click 8.5.1 (14 of 23)
  and pass on a reference implementation (23 of 23).
- `observe/`: what happens when both color variables are set (recorded, not scored)
- `results/`: scores of the published runs (`staggered/`, `concurrent/`, `after-fixes/`, `no-declare/`)
- `analyze.py`: the team trial's scores plus duplicates, color placement, judge notices and messages per pair

```bash
python evals/team_trial/run.py --suite evals/semantic_trial --judge claude-code --arm ensemble --run 1 --root DIR
python evals/team_trial/run.py --suite evals/semantic_trial --arm baseline --run 1 --root DIR
python evals/team_trial/run.py --suite evals/semantic_trial --judge claude-code --no-declare --arm ensemble --run 8 --root DIR
python evals/semantic_trial/analyze.py --root DIR
```

`DIR` holds `click-upstream` (a Click clone), `venv-tests` and `wheelhouse`, as for the team trial.
