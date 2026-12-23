# False-alarm sweeps (2026-12-22)

Method and conclusions: [docs/EVALS.md](../../../../docs/EVALS.md#false-alarms).

| File | What |
|---|---|
| `before-sweep.md` | Benchmark report, Ensemble arm, code of c864f93 (runs 1–2 of each scenario; duplicate scenarios 5) |
| `after-sweep.md` | Same, after shell checks and ignoring the person's own sessions; Ensemble and judge arms |
| `judge-confirm-sweep.md` | Judge arm after the own-session and once-per-pair fixes, duplicate scenarios, 3 runs |
| `final-sweep.md` | All changes in, Ensemble arm, runs 1–2 of each scenario |
| `final-dup-sweep.md` | All changes in, duplicate scenarios, Ensemble and judge arms, 5 runs |
| `quiet-repeats-sweep.md` | After repeats stopped being shown again (a21e064), Ensemble arm, runs 1–2 |
| `hold-sweep.md` | Edits held back once before a medium or high warning (85a4c20), same runs |
| `merging-sweep.md` | Conflict resolutions alarm nobody (6f2e85d), same runs |
| `hold-once-sweep.md` | An edit held at most once per file and session (4166228), same runs |
| `labels-*.md` | `alarms.py label` summary per sweep and arm (runs 1–2; all runs for the judge confirmation) |
| `labels-*.jsonl` | One labelled alarm per line: run, recipient, teammates, kind, severity, files, text, label |

Paths in the labels are relative to the scenario repository; names are the scenarios' alice, bob and
carol.
