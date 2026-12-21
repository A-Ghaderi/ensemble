from shop.pricing import format_price


def test_thousands():
    assert format_price(123456) == "$1,234.56"
    assert format_price(-123456) == "-$1,234.56"
    assert format_price(100000000) == "$1,000,000.00"
    assert format_price(5) == "$0.05"
