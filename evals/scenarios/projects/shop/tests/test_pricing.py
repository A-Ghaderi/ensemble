import pytest

from shop.pricing import format_price, price_with_tax


def test_tax_by_region():
    assert price_with_tax(1000) == 1080
    assert price_with_tax(1000, "EU") == 1200


def test_unknown_region():
    with pytest.raises(ValueError):
        price_with_tax(1000, "MARS")


def test_format_price():
    assert format_price(1234) == "$12.34"
    assert format_price(5) == "$0.05"
    assert format_price(-250) == "-$2.50"
