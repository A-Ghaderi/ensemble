"""An event log. Each event is a dict: ``{"kind": str, "sku": str, "qty": int}``."""


class EventLog:
    def __init__(self) -> None:
        self.events: list[dict] = []

    def record(self, kind: str, sku: str, qty: int) -> None:
        self.events.append({"kind": kind, "sku": sku, "qty": qty})

    def of_type(self, kind: str) -> list[dict]:
        return [e for e in self.events if e["kind"] == kind]
