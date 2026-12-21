"""A shopping cart."""

from __future__ import annotations

from dataclasses import dataclass, field

from shop.pricing import DEFAULT_REGION, price_with_tax


@dataclass
class Item:
    sku: str
    cents: int
    quantity: int = 1


@dataclass
class Cart:
    user_id: int
    region: str = DEFAULT_REGION
    items: list[Item] = field(default_factory=list)

    def add(self, sku: str, cents: int, quantity: int = 1) -> None:
        for item in self.items:
            if item.sku == sku:
                item.quantity += quantity
                return
        self.items.append(Item(sku, cents, quantity))

    def subtotal(self) -> int:
        return sum(item.cents * item.quantity for item in self.items)

    def total(self) -> int:
        """Subtotal plus tax for the cart's region."""
        return price_with_tax(self.subtotal(), self.region)

    def remove(self, sku: str, quantity: int | None = None) -> None:
        for item in self.items:
            if item.sku == sku:
                if quantity is None or item.quantity <= quantity:
                    self.items.remove(item)
                else:
                    item.quantity -= quantity
                return
        raise KeyError(sku)
