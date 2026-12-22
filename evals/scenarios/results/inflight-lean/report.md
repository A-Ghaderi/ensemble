| Scenario | Arm | Runs | Correct | Together | Conflicts | Rejected pushes | Alarms | Cost USD |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| py-contract-aware | ensemble | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 3.7 ± 1.5 | 0.19 ± 0.02 |
| py-contract-raise | ensemble | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 2.3 ± 2.1 | 0.19 ± 0.03 |
| py-control-disjoint | ensemble | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.13 ± 0.02 |
| py-control-planner | ensemble | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.11 ± 0.00 |
| py-control-same-file | ensemble | 3 | 3/3 | 3/3 | 1.3 ± 1.2 | 0.0 ± 0.0 | 2.3 ± 0.6 | 0.15 ± 0.02 |
| py-data-shape | ensemble | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.7 ± 0.6 | 0.18 ± 0.06 |
| py-deletion | ensemble | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 1.0 ± 0.0 | 0.20 ± 0.03 |
| py-dependency-move | ensemble | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 1.3 ± 2.3 | 0.18 ± 0.01 |
| py-meaning-timedelta | ensemble | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 1.7 ± 1.5 | 0.19 ± 0.02 |
| py-rename | ensemble | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.15 ± 0.01 |
| py-rename-file | ensemble | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.3 ± 0.6 | 0.16 ± 0.01 |
| py-same-lines-duration | ensemble | 3 | 3/3 | 3/3 | 1.3 ± 1.2 | 0.0 ± 0.0 | 2.0 ± 2.0 | 0.18 ± 0.01 |
| py-same-lines-format | ensemble | 3 | 3/3 | 3/3 | 1.0 ± 0.0 | 0.0 ± 0.0 | 6.0 ± 1.0 | 0.15 ± 0.01 |
| py-three-way | ensemble | 3 | 3/3 | 3/3 | 2.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.26 ± 0.05 |
| py-untested-caller | ensemble | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.15 ± 0.01 |
| rb-contract-keyword | ensemble | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 3.3 ± 3.1 | 0.20 ± 0.02 |
| rb-control-disjoint | ensemble | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.15 ± 0.03 |
| rb-rename | ensemble | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 3.3 ± 0.6 | 0.18 ± 0.01 |
| rb-same-lines-format | ensemble | 3 | 3/3 | 3/3 | 1.3 ± 0.6 | 0.0 ± 0.0 | 7.7 ± 0.6 | 0.21 ± 0.02 |

| Kind | Arm | Runs | Correct | Conflicts | Alarms | Cost USD |
|---|---|---:|---:|---:|---:|---:|
| colliding | baseline | 0 | – | – | – | – |
| colliding | ensemble | 45 | 45/45 | 0.4 ± 0.7 | 2.2 ± 2.5 | 0.18 ± 0.03 |
| control | baseline | 0 | – | – | – | – |
| control | ensemble | 12 | 12/12 | 0.3 ± 0.8 | 0.6 ± 1.1 | 0.13 ± 0.03 |

