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
    if not 0 <= percent <= 100:
        raise ValueError("percent must be between 0 and 100")
    return round(cents * (100 - percent) / 100)


def parse_price(text: str) -> int:
    import re

    found = re.fullmatch(r"(-?)\$?(\d+)(?:\.(\d{1,2}))?", text.strip())
    if not found:
        raise ValueError(f"not a price: {text!r}")
    cents = int(found[2]) * 100 + int((found[3] or "0").ljust(2, "0"))
    return -cents if found[1] else cents
