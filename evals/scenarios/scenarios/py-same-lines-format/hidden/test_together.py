from shop.pricing import format_price


def test_both():
    assert format_price(123456, "EUR") == "€1,234.56"
    assert format_price(-123456, "GBP") == "-£1,234.56"
