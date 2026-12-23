# Simulated working day (2026-12-23)

`python evals/day/simulate.py --days 5`: 3 people, 7 working hours, seeds 1-5. Before: code of 86a14ef. After: a warning a session was just shown is not shown again until something changes; a teammate's change to other functions of a file you edited is a low notice.

## Before

Per person-hour, mean over people and days (± sd over days). 3 people, 7 working hours a day.

| Overlap | Edits | Shown warnings | Alarms | from warnings | from notifications | Repeats | Stale | Same code | first in a session | Refused |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0% | 14.8 ± 0.2 | 0.3 ± 0.2 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.1 ± 0.1 | 0.1 ± 0.1 | 0.1 ± 0.1 | 0.0 ± 0.0 | 0.0 ± 0.0 |
| 20% | 14.8 ± 0.2 | 1.7 ± 1.1 | 0.4 ± 0.4 | 0.1 ± 0.2 | 0.3 ± 0.3 | 1.4 ± 1.1 | 0.2 ± 0.2 | 0.2 ± 0.2 | 0.0 ± 0.1 | 0.0 ± 0.0 |
| 50% | 14.8 ± 0.2 | 4.2 ± 1.8 | 1.8 ± 0.7 | 0.7 ± 0.2 | 1.1 ± 0.6 | 3.6 ± 1.8 | 0.5 ± 0.4 | 0.8 ± 0.3 | 0.2 ± 0.1 | 0.0 ± 0.0 |

## After

Per person-hour, mean over people and days (± sd over days). 3 people, 7 working hours a day.

| Overlap | Edits | Shown warnings | Alarms | from warnings | from notifications | Repeats | Stale | Same code | first in a session | Refused |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0% | 14.8 ± 0.2 | 0.2 ± 0.1 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.1 ± 0.1 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 |
| 20% | 14.8 ± 0.2 | 0.5 ± 0.2 | 0.2 ± 0.2 | 0.1 ± 0.1 | 0.1 ± 0.1 | 0.1 ± 0.1 | 0.1 ± 0.1 | 0.1 ± 0.1 | 0.0 ± 0.1 | 0.0 ± 0.0 |
| 50% | 14.8 ± 0.2 | 1.4 ± 0.6 | 0.8 ± 0.2 | 0.4 ± 0.2 | 0.3 ± 0.1 | 0.5 ± 0.3 | 0.2 ± 0.1 | 0.5 ± 0.2 | 0.2 ± 0.1 | 0.0 ± 0.0 |

## Totals (all days and people)

Before:
```
0%: edits 1557, shown_warnings 30, alarms 3, alarm_warnings 0, alarm_notifications 3, repeat 14, stale 9, same_code 10, same_code_first 0, refused 0, same_code_first_warning 0, same_code_first_notification 0, tasks 97
20%: edits 1557, shown_warnings 176, alarms 43, alarm_warnings 15, alarm_notifications 28, repeat 145, stale 24, same_code 18, same_code_first 5, refused 0, same_code_first_warning 5, same_code_first_notification 0, tasks 98
50%: edits 1557, shown_warnings 438, alarms 184, alarm_warnings 70, alarm_notifications 114, repeat 374, stale 57, same_code 82, same_code_first 25, refused 0, same_code_first_warning 21, same_code_first_notification 4, tasks 97
```
After:
```
0%: edits 1557, shown_warnings 16, alarms 0, alarm_warnings 0, alarm_notifications 0, repeat 0, stale 8, same_code 0, same_code_first 0, refused 0, same_code_first_warning 0, same_code_first_notification 0, tasks 97
20%: edits 1557, shown_warnings 50, alarms 18, alarm_warnings 10, alarm_notifications 8, repeat 9, stale 11, same_code 10, same_code_first 5, refused 0, same_code_first_warning 5, same_code_first_notification 0, tasks 98
50%: edits 1557, shown_warnings 150, alarms 80, alarm_warnings 44, alarm_notifications 36, repeat 49, stale 17, same_code 51, same_code_first 23, refused 0, same_code_first_warning 21, same_code_first_notification 2, tasks 97
```
