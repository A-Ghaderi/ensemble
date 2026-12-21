"""Shipping costs, by parcel weight."""

import math

from . import catalog


def parcel_weight_g(lines: dict[str, int]) -> int:
    """The weight in grams of an order's lines ({sku: quantity})."""
    return sum(catalog.get(sku).weight_g * qty for sku, qty in lines.items())


def cost_cents(lines: dict[str, int]) -> int:
    grams = parcel_weight_g(lines)
    if grams == 0:
        return 0
    if grams <= 2000:
        return 499
    if grams <= 10000:
        return 899
    return 899 + 100 * math.ceil((grams - 10000) / 1000)
