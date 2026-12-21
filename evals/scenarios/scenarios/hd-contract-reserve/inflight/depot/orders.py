"""Orders: lines, totals, and reserving stock."""

from . import catalog, pricing, shipping
from .stock import OutOfStock, Stock


class Order:
    def __init__(self, customer: str, region: str = "EU", discount: int = 0) -> None:
        self.customer = customer
        self.region = region
        self.discount = discount
        self.lines: dict[str, int] = {}

    def add(self, sku: str, qty: int = 1) -> None:
        catalog.get(sku)
        self.lines[sku] = self.lines.get(sku, 0) + qty

    def subtotal(self) -> int:
        return sum(catalog.get(sku).price_cents * qty for sku, qty in self.lines.items())

    def total(self) -> int:
        goods = pricing.with_tax(pricing.apply_discount(self.subtotal(), self.discount), self.region)
        return goods + shipping.cost_cents(self.lines)

    def place(self, stock: Stock) -> bool:
        """Reserve every line, or none: False if any is out of stock."""
        held: list[tuple[str, int]] = []
        for sku, qty in self.lines.items():
            try:
                stock.reserve(sku, qty)
            except OutOfStock:
                for done, n in held:
                    stock.release(done, n)
                return False
            held.append((sku, qty))
        return True
