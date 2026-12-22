"""Summaries of the event log."""

from .events import EventLog


def summary(log: EventLog) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for event in log.events:
        per_sku = out.setdefault(event["kind"], {})
        per_sku[event["sku"]] = per_sku.get(event["sku"], 0) + event["qty"]
    return out
