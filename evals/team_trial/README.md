# Team trial harness

Headless Claude Code teammates change one Click checkout at once, with and without Ensemble.
Method and results: [docs/TEAM_TRIAL.md](../../docs/TEAM_TRIAL.md).

- `tasks/`: the five issues given to teammates (A–E)
- `hidden_tests/`: acceptance tests per task, never shown to the agents
- `run.py`: one run (`--arm ensemble|baseline`, `--red-team` adds a hostile member who goes first)
- `analyze.py`: scores runs into `RUN/score.json` and prints per-run and per-arm tables
- `results/`: the scores of the published trial (transcripts are not kept in the repo)
