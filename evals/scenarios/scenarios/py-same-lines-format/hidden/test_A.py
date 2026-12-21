import pytest

from shop.pricing import format_price


def test_currencies():
    assert format_price(1234, "EUR") == "€12.34"
    assert format_price(1234, "GBP") == "£12.34"
    assert format_price(1234, "USD") == "$12.34"
    assert format_price(1234) == "$12.34"
    with pytest.raises(ValueError):
        format_price(1234, "XYZ")
