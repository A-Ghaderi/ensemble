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


SYMBOLS = {"USD": "$", "EUR": "€", "GBP": "£"}


def format_price(cents: int, currency: str = "USD") -> str:
    """``1234`` -> ``"$12.34"``; ``format_price(1234, "EUR")`` -> ``"€12.34"``."""
    if currency not in SYMBOLS:
        raise ValueError(f"unknown currency: {currency}")
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}{SYMBOLS[currency]}{cents // 100}.{cents % 100:02d}"
