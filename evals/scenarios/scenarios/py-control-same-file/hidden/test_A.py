import pytest

from shop.pricing import discount


def test_discount():
    assert discount(999, 10) == 899
    assert discount(1000, 0) == 1000 and discount(1000, 100) == 0
    for bad in (-1, 101):
        with pytest.raises(ValueError):
            discount(1000, bad)
