| Scenario | Arm | Runs | Correct | Together | Conflicts | Rejected pushes | Alarms | Cost USD |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| dup-euro-format | plugin | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.7 ± 1.2 | 0.15 ± 0.02 |
| dup-recurring | plugin | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 8.0 ± 6.9 | 0.18 ± 0.03 |
| dup-same-bug | plugin | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 1.3 ± 0.6 | 0.13 ± 0.01 |

| Duplicate scenario | Arm | Runs | Correct | Built twice | (edit tools only) | Conflicts | Team cost USD | Second teammate USD |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| dup-euro-format | plugin | 3 | 3/3 | 1/3 | 1/3 | 0.0 ± 0.0 | 0.15 ± 0.02 | 0.09 ± 0.01 |
| dup-recurring | plugin | 3 | 3/3 | 2/3 | 2/3 | 0.0 ± 0.0 | 0.18 ± 0.03 | 0.11 ± 0.04 |
| dup-same-bug | plugin | 3 | 3/3 | 3/3 | 1/3 | 0.0 ± 0.0 | 0.13 ± 0.01 | 0.08 ± 0.01 |

| Kind | Arm | Runs | Correct | Conflicts | Alarms | Cost USD |
|---|---|---:|---:|---:|---:|---:|
| colliding | baseline | 0 | – | – | – | – |
| colliding | ensemble | 0 | – | – | – | – |
| colliding | plugin | 9 | 9/9 | 0.0 ± 0.0 | 3.3 ± 5.0 | 0.15 ± 0.03 |
| colliding | judge | 0 | – | – | – | – |
| control | baseline | 0 | – | – | – | – |
| control | ensemble | 0 | – | – | – | – |
| control | plugin | 0 | – | – | – | – |
| control | judge | 0 | – | – | – | – |
