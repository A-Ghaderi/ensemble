"""Prices and tax. Amounts are integer cents."""

TAX_RATES = {"US": 0.08, "EU": 0.20, "UK": 0.20}
DEFAULT_REGION = "US"


def price_with_tax(cents: int, region: str = DEFAULT_REGION) -> int:
    """The price including the region's sales tax, rounded to the nearest cent."""
    if region not in TAX_RATES:
        raise ValueError(f"unknown region: {region}")
    return round(cents * (1 + TAX_RATES[region]))


def cents_to_dollars(cents: int) -> float:
    return cents / 100


def format_price(cents: int) -> str:
    """``1234`` -> ``"$12.34"``."""
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}${cents // 100}.{cents % 100:02d}"


def discount(cents: int, percent: float) -> int:
    """The price after a percentage discount, to the nearest cent."""
    if not 0 <= percent <= 100:
        raise ValueError("percent must be between 0 and 100")
    return round(cents * (100 - percent) / 100)
