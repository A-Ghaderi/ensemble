"""An event log. Each event is a dict: ``{"type": str, "sku": str, "qty": int}``."""


class EventLog:
    def __init__(self) -> None:
        self.events: list[dict] = []

    def record(self, type_: str, sku: str, qty: int) -> None:
        self.events.append({"type": type_, "sku": sku, "qty": qty})

    def of_type(self, type_: str) -> list[dict]:
        return [e for e in self.events if e["type"] == type_]
