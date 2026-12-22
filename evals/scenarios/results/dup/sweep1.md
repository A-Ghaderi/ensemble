| Scenario | Arm | Runs | Correct | Together | Conflicts | Rejected pushes | Alarms | Cost USD |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| dup-euro-format | baseline | 5 | 5/5 | 5/5 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.14 ± 0.02 |
| dup-euro-format | ensemble | 5 | 5/5 | 5/5 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.16 ± 0.02 |
| dup-recurring | baseline | 5 | 5/5 | 5/5 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.18 ± 0.02 |
| dup-recurring | ensemble | 5 | 5/5 | 5/5 | 0.0 ± 0.0 | 0.0 ± 0.0 | 3.2 ± 5.2 | 0.15 ± 0.04 |
| dup-same-bug | baseline | 5 | 5/5 | 5/5 | 1.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.11 ± 0.00 |
| dup-same-bug | ensemble | 5 | 5/5 | 5/5 | 0.4 ± 0.9 | 0.0 ± 0.0 | 2.0 ± 1.9 | 0.12 ± 0.02 |

| Duplicate scenario | Arm | Runs | Correct | Built twice | (edit tools only) | Conflicts | Team cost USD | Second teammate USD |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| dup-euro-format | baseline | 5 | 5/5 | 2/5 | 2/5 | 0.0 ± 0.0 | 0.14 ± 0.02 | 0.08 ± 0.02 |
| dup-euro-format | ensemble | 5 | 5/5 | 0/5 | 0/5 | 0.0 ± 0.0 | 0.16 ± 0.02 | 0.11 ± 0.03 |
| dup-recurring | baseline | 5 | 5/5 | 5/5 | 4/5 | 0.0 ± 0.0 | 0.18 ± 0.02 | 0.10 ± 0.03 |
| dup-recurring | ensemble | 5 | 5/5 | 2/5 | 2/5 | 0.0 ± 0.0 | 0.15 ± 0.04 | 0.09 ± 0.04 |
| dup-same-bug | baseline | 5 | 5/5 | 5/5 | 0/5 | 1.0 ± 0.0 | 0.11 ± 0.00 | 0.05 ± 0.00 |
| dup-same-bug | ensemble | 5 | 5/5 | 4/5 | 3/5 | 0.4 ± 0.9 | 0.12 ± 0.02 | 0.07 ± 0.01 |

| Kind | Arm | Runs | Correct | Conflicts | Alarms | Cost USD |
|---|---|---:|---:|---:|---:|---:|
| colliding | baseline | 15 | 15/15 | 0.3 ± 0.5 | 0.0 ± 0.0 | 0.14 ± 0.03 |
| colliding | ensemble | 15 | 15/15 | 0.1 ± 0.5 | 1.7 ± 3.3 | 0.15 ± 0.03 |
| control | baseline | 0 | – | – | – | – |
| control | ensemble | 0 | – | – | – | – |
