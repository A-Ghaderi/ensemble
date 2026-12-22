| Scenario | Arm | Runs | Correct | Together | Conflicts | Rejected pushes | Alarms | Cost USD |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| py-contract-aware | baseline | 3 | 3/3 | 3/3 | 1.3 ± 0.6 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.20 ± 0.03 |
| py-contract-aware | ensemble | 3 | 3/3 | 3/3 | 2.0 ± 0.0 | 0.0 ± 0.0 | 2.7 ± 4.6 | 0.21 ± 0.05 |
| py-contract-raise | baseline | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.12 ± 0.02 |
| py-contract-raise | ensemble | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.15 ± 0.03 |
| py-control-disjoint | baseline | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.09 ± 0.01 |
| py-control-disjoint | ensemble | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.12 ± 0.02 |
| py-control-planner | baseline | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.11 ± 0.03 |
| py-control-planner | ensemble | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.13 ± 0.02 |
| py-control-same-file | baseline | 3 | 3/3 | 3/3 | 0.3 ± 0.6 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.13 ± 0.03 |
| py-control-same-file | ensemble | 3 | 3/3 | 3/3 | 2.7 ± 0.6 | 0.0 ± 0.0 | 1.7 ± 1.5 | 0.16 ± 0.04 |
| py-control-solo | baseline | 3 | 3/3 | 0/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.04 ± 0.00 |
| py-control-solo | ensemble | 3 | 3/3 | 0/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.05 ± 0.00 |
| py-data-shape | baseline | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.13 ± 0.02 |
| py-data-shape | ensemble | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.16 ± 0.02 |
| py-deletion | baseline | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.16 ± 0.00 |
| py-deletion | ensemble | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.3 ± 0.6 | 0.16 ± 0.02 |
| py-dependency-move | baseline | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.20 ± 0.03 |
| py-dependency-move | ensemble | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 3.3 ± 1.2 | 0.21 ± 0.05 |
| py-meaning-timedelta | baseline | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.15 ± 0.01 |
| py-meaning-timedelta | ensemble | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.17 ± 0.04 |
| py-rename | baseline | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.3 ± 0.6 | 0.0 ± 0.0 | 0.14 ± 0.01 |
| py-rename | ensemble | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.3 ± 0.6 | 0.16 ± 0.03 |
| py-rename-file | baseline | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.10 ± 0.01 |
| py-rename-file | ensemble | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.14 ± 0.06 |
| py-same-lines-duration | baseline | 3 | 3/3 | 3/3 | 1.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.14 ± 0.01 |
| py-same-lines-duration | ensemble | 3 | 2/3 | 3/3 | 2.0 ± 0.0 | 0.0 ± 0.0 | 2.7 ± 3.1 | 0.17 ± 0.02 |
| py-same-lines-format | baseline | 3 | 3/3 | 3/3 | 1.3 ± 0.6 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.15 ± 0.03 |
| py-same-lines-format | ensemble | 3 | 3/3 | 3/3 | 2.0 ± 0.0 | 0.0 ± 0.0 | 1.7 ± 2.9 | 0.17 ± 0.02 |
| py-three-way | baseline | 3 | 3/3 | 3/3 | 2.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.23 ± 0.02 |
| py-three-way | ensemble | 3 | 3/3 | 3/3 | 2.0 ± 0.0 | 0.0 ± 0.0 | 3.7 ± 4.7 | 0.25 ± 0.08 |
| py-untested-caller | baseline | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.13 ± 0.03 |
| py-untested-caller | ensemble | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.14 ± 0.05 |
| rb-contract-keyword | baseline | 3 | 3/3 | 3/3 | 0.3 ± 0.6 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.20 ± 0.01 |
| rb-contract-keyword | ensemble | 3 | 3/3 | 3/3 | 0.7 ± 1.2 | 0.0 ± 0.0 | 3.0 ± 3.0 | 0.18 ± 0.06 |
| rb-control-disjoint | baseline | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.13 ± 0.01 |
| rb-control-disjoint | ensemble | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.13 ± 0.05 |
| rb-rename | baseline | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.16 ± 0.01 |
| rb-rename | ensemble | 3 | 3/3 | 3/3 | 0.0 ± 0.0 | 0.0 ± 0.0 | 2.7 ± 0.6 | 0.17 ± 0.06 |
| rb-same-lines-format | baseline | 3 | 3/3 | 3/3 | 1.7 ± 0.6 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.18 ± 0.01 |
| rb-same-lines-format | ensemble | 3 | 3/3 | 3/3 | 2.0 ± 1.0 | 0.0 ± 0.0 | 2.7 ± 2.5 | 0.17 ± 0.04 |

| Kind | Arm | Runs | Correct | Conflicts | Alarms | Cost USD |
|---|---|---:|---:|---:|---:|---:|
| colliding | baseline | 45 | 45/45 | 0.5 ± 0.8 | 0.0 ± 0.0 | 0.16 ± 0.04 |
| colliding | ensemble | 45 | 44/45 | 0.7 ± 1.0 | 1.5 ± 2.4 | 0.17 ± 0.05 |
| control | baseline | 15 | 15/15 | 0.1 ± 0.3 | 0.0 ± 0.0 | 0.10 ± 0.04 |
| control | ensemble | 15 | 15/15 | 0.5 ± 1.1 | 0.3 ± 0.9 | 0.12 ± 0.05 |

