"""Totals are computed in cents."""

from __future__ import annotations

import dataclasses
from enum import Enum

from ..customers.customer import Customer
from ..money import Money, add
from . import tax

DEFAULT_CURRENCY = "EUR"


class Status(Enum):
    DRAFT = "draft"
    SENT = "sent"


@dataclasses.dataclass
class LineItem:
    sku: str
    quantity: int
    unit_price: Money


def _round_cents(value: float) -> float:
    return round(value * 100) / 100


def format_amount(amount: Money, currency: str = DEFAULT_CURRENCY) -> str:
    label = f"{currency} {{{amount.cents / 100}}}"
    return label.replace("{", "").replace("}", "")


async def fetch_rates(
    region: str,
    timeout: float = 2.0,
) -> dict[str, float]:
    return {region: timeout}


class Invoice:
    prefix = "INV"

    def __init__(self, id: str, customer: Customer) -> None:
        self.id = id
        self.customer = customer
        self.lines: list[LineItem] = []
        self.status = Status.DRAFT

    def title(self) -> str:
        return f"{Invoice.prefix}-{self.id}"

    def add_line(self, item: LineItem) -> None:
        self.lines.append(item)

    @property
    def total(self) -> Money:
        total = Money(0)
        for line in self.lines:
            total = add(total, Money(line.unit_price.cents * line.quantity))
        return total

    def _validate(self) -> list[str]:
        problems = []
        for line in self.lines:
            if line.quantity <= 0:
                problems.append(f"line {line.sku}: quantity")
        return problems

    async def send(self, to: str) -> bool:
        if self._validate():
            return False
        self.status = Status.SENT
        return await tax.notify(to, self.id)

    @classmethod
    def from_json(cls, data: dict) -> Invoice:
        return cls(data["id"], data["customer"])

    class Builder:
        def build(self) -> Invoice:
            return Invoice("", Customer("", ""))
