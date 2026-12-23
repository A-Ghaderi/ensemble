| Scenario | Arm | Runs | Correct | Together | Conflicts | Rejected pushes | Alarms | Cost USD |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| dup-euro-format | ensemble | 5 | 5/5 | 5/5 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.14 ± 0.02 |
| dup-euro-format | judge | 5 | 5/5 | 5/5 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.14 ± 0.01 |
| dup-recurring | ensemble | 5 | 5/5 | 5/5 | 0.4 ± 0.5 | 0.0 ± 0.0 | 9.0 ± 5.2 | 0.19 ± 0.04 |
| dup-recurring | judge | 5 | 5/5 | 5/5 | 0.0 ± 0.0 | 0.0 ± 0.0 | 9.8 ± 5.8 | 0.22 ± 0.07 |
| dup-same-bug | ensemble | 5 | 5/5 | 5/5 | 0.4 ± 0.9 | 0.0 ± 0.0 | 1.6 ± 1.5 | 0.14 ± 0.02 |
| dup-same-bug | judge | 5 | 5/5 | 5/5 | 0.8 ± 1.1 | 0.0 ± 0.0 | 4.6 ± 0.9 | 0.14 ± 0.01 |

| Duplicate scenario | Arm | Runs | Correct | Built twice | (edit tools only) | Conflicts | Team cost USD | Second teammate USD |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| dup-euro-format | ensemble | 5 | 5/5 | 0/5 | 0/5 | 0.0 ± 0.0 | 0.14 ± 0.02 | 0.09 ± 0.03 |
| dup-euro-format | judge | 5 | 5/5 | 0/5 | 0/5 | 0.0 ± 0.0 | 0.14 ± 0.01 | 0.08 ± 0.01 |
| dup-recurring | ensemble | 5 | 5/5 | 5/5 | 3/5 | 0.4 ± 0.5 | 0.19 ± 0.04 | 0.12 ± 0.04 |
| dup-recurring | judge | 5 | 5/5 | 3/5 | 3/5 | 0.0 ± 0.0 | 0.22 ± 0.07 | 0.15 ± 0.06 |
| dup-same-bug | ensemble | 5 | 5/5 | 3/5 | 2/5 | 0.4 ± 0.9 | 0.14 ± 0.02 | 0.09 ± 0.01 |
| dup-same-bug | judge | 5 | 5/5 | 5/5 | 3/5 | 0.8 ± 1.1 | 0.14 ± 0.01 | 0.08 ± 0.02 |

| Kind | Arm | Runs | Correct | Conflicts | Alarms | Cost USD |
|---|---|---:|---:|---:|---:|---:|
| colliding | baseline | 0 | – | – | – | – |
| colliding | ensemble | 15 | 15/15 | 0.3 ± 0.6 | 3.5 ± 5.0 | 0.16 ± 0.03 |
| colliding | plugin | 0 | – | – | – | – |
| colliding | judge | 15 | 15/15 | 0.3 ± 0.7 | 4.8 ± 5.2 | 0.16 ± 0.05 |
| control | baseline | 0 | – | – | – | – |
| control | ensemble | 0 | – | – | – | – |
| control | plugin | 0 | – | – | – | – |
| control | judge | 0 | – | – | – | – |
