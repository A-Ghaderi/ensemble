import pytest

from shop.pricing import parse_price


def test_parse():
    assert parse_price("$12.34") == 1234
    assert parse_price("12") == 1200
    assert parse_price("-$2.50") == -250
    assert parse_price("0.5") == 50
    for bad in ("", "abc", "$1.234", "12$"):
        with pytest.raises(ValueError):
            parse_price(bad)
