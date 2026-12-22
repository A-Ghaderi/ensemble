"""Shipping costs, by parcel weight."""

import math

from . import catalog


def parcel_weight(lines: dict[str, int]) -> float:
    """The weight in kilograms of an order's lines ({sku: quantity})."""
    return sum(catalog.get(sku).weight * qty for sku, qty in lines.items())


def cost_cents(lines: dict[str, int]) -> int:
    kg = parcel_weight(lines)
    if kg == 0:
        return 0
    if kg <= 2:
        return 499
    if kg <= 10:
        return 899
    return 899 + 100 * math.ceil(kg - 10)
