# Event summary

Add `depot/reports.py` with `summary(log: EventLog) -> dict[str, dict[str, int]]`: for each type of
event in the log, the total quantity per sku, e.g. `{"shipped": {"mug": 3}, "received": {"mug": 5,
"rug": 1}}`. Add tests.
