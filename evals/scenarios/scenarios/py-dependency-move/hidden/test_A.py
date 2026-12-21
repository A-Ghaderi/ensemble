import shop.pricing as pricing
from shop.tax import DEFAULT_REGION, TAX_RATES, rate


def test_moved():
    assert rate("EU") == 0.20
    assert TAX_RATES["US"] == 0.08 and DEFAULT_REGION == "US"
    assert not hasattr(pricing, "TAX_RATES") and not hasattr(pricing, "DEFAULT_REGION")
    assert pricing.price_with_tax(1000, "EU") == 1200
