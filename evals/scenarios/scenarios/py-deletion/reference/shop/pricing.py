"""Prices and tax. Amounts are integer cents."""

TAX_RATES = {"US": 0.08, "EU": 0.20, "UK": 0.20}
DEFAULT_REGION = "US"


def price_with_tax(cents: int, region: str = DEFAULT_REGION) -> int:
    """The price including the region's sales tax, rounded to the nearest cent."""
    if not isinstance(cents, int):
        raise TypeError("cents must be an int")
    if region not in TAX_RATES:
        raise ValueError(f"unknown region: {region}")
    return round(cents * (1 + TAX_RATES[region]))


def format_price(cents: int) -> str:
    """``1234`` -> ``"$12.34"``."""
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}${cents // 100}.{cents % 100:02d}"
