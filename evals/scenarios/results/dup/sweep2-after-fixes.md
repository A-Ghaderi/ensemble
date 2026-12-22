| Scenario | Arm | Runs | Correct | Together | Conflicts | Rejected pushes | Alarms | Cost USD |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| dup-euro-format | ensemble | 5 | 5/5 | 5/5 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.4 ± 0.5 | 0.15 ± 0.03 |
| dup-recurring | ensemble | 5 | 5/5 | 5/5 | 0.0 ± 0.0 | 0.0 ± 0.0 | 6.2 ± 6.3 | 0.18 ± 0.06 |
| dup-same-bug | ensemble | 5 | 5/5 | 5/5 | 0.4 ± 0.9 | 0.0 ± 0.0 | 2.4 ± 0.9 | 0.12 ± 0.03 |

| Duplicate scenario | Arm | Runs | Correct | Built twice | (edit tools only) | Conflicts | Team cost USD | Second teammate USD |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| dup-euro-format | ensemble | 5 | 5/5 | 1/5 | 1/5 | 0.0 ± 0.0 | 0.15 ± 0.03 | 0.10 ± 0.03 |
| dup-recurring | ensemble | 5 | 5/5 | 3/5 | 2/5 | 0.0 ± 0.0 | 0.18 ± 0.06 | 0.10 ± 0.05 |
| dup-same-bug | ensemble | 5 | 5/5 | 5/5 | 5/5 | 0.4 ± 0.9 | 0.12 ± 0.03 | 0.07 ± 0.02 |

| Kind | Arm | Runs | Correct | Conflicts | Alarms | Cost USD |
|---|---|---:|---:|---:|---:|---:|
| colliding | baseline | 0 | – | – | – | – |
| colliding | ensemble | 15 | 15/15 | 0.1 ± 0.5 | 3.0 ± 4.2 | 0.15 ± 0.05 |
| control | baseline | 0 | – | – | – | – |
| control | ensemble | 0 | – | – | – | – |
