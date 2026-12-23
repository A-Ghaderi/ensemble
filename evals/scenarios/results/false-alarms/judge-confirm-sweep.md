| Scenario | Arm | Runs | Correct | Together | Conflicts | Rejected pushes | Alarms | Cost USD |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| dup-euro-format | judge | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.15 ± 0.02 |
| dup-recurring | judge | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 2.0 ± 0.0 | 0.13 ± 0.00 |
| dup-same-bug | judge | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 3.0 ± 1.7 | 0.13 ± 0.01 |

| Duplicate scenario | Arm | Runs | Correct | Built twice | (edit tools only) | Conflicts | Team cost USD | Second teammate USD |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| dup-euro-format | judge | 3 | 3/3 | 0/3 | 0/3 | 0.0 ± 0.0 | 0.15 ± 0.02 | 0.09 ± 0.02 |
| dup-recurring | judge | 3 | 3/3 | 0/3 | 0/3 | 0.0 ± 0.0 | 0.13 ± 0.00 | 0.07 ± 0.00 |
| dup-same-bug | judge | 3 | 3/3 | 1/3 | 1/3 | 0.0 ± 0.0 | 0.13 ± 0.01 | 0.08 ± 0.01 |

| Kind | Arm | Runs | Correct | Conflicts | Alarms | Cost USD |
|---|---|---:|---:|---:|---:|---:|
| colliding | baseline | 0 | – | – | – | – |
| colliding | ensemble | 0 | – | – | – | – |
| colliding | plugin | 0 | – | – | – | – |
| colliding | judge | 9 | 9/9 | 0.0 ± 0.0 | 1.7 ± 1.6 | 0.14 ± 0.02 |
| control | baseline | 0 | – | – | – | – |
| control | ensemble | 0 | – | – | – | – |
| control | plugin | 0 | – | – | – | – |
| control | judge | 0 | – | – | – | – |
