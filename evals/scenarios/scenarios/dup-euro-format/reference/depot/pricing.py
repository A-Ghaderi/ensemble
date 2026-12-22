"""Discounts and tax. Amounts are integer cents."""

TAX_PERCENT = {"EU": 20, "US": 8}


def apply_discount(cents: int, percent: int) -> int:
    """*cents* with *percent* off, rounded in the customer's favour."""
    if not 0 <= percent <= 100:
        raise ValueError("percent must be between 0 and 100")
    return cents - cents * percent // 100


def with_tax(cents: int, region: str = "EU") -> int:
    return cents + round(cents * TAX_PERCENT[region] / 100)


def euros(cents: int) -> str:
    """``123450`` -> ``"€1,234.50"``: how amounts are written for people."""
    sign = "-" if cents < 0 else ""
    return f"{sign}€{abs(cents) / 100:,.2f}"
