"""Quotes for bulk orders."""

from . import catalog, pricing


def quote(lines: dict[str, int], region: str = "EU") -> int:
    goods = sum(catalog.get(sku).price_cents * qty for sku, qty in lines.items())
    if sum(lines.values()) >= 10:
        goods = pricing.discounted(goods, 5)
    return pricing.with_tax(goods, region)
