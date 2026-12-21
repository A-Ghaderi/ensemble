"""Prices and tax. Amounts are integer cents."""

from shop import tax


def price_with_tax(cents: int, region: str = tax.DEFAULT_REGION) -> int:
    return round(cents * (1 + tax.rate(region)))


def cents_to_dollars(cents: int) -> float:
    return cents / 100


def format_price(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}${cents // 100}.{cents % 100:02d}"
