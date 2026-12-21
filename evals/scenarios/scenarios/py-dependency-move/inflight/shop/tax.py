"""Tax rates by region."""

TAX_RATES = {"US": 0.08, "EU": 0.20, "UK": 0.20}
DEFAULT_REGION = "US"


def rate(region: str) -> float:
    if region not in TAX_RATES:
        raise ValueError(f"unknown region: {region}")
    return TAX_RATES[region]
