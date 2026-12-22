import pytest

from depot import pricing


def test_apply_discount():
    assert pricing.apply_discount(1000, 15) == 850
    assert pricing.apply_discount(999, 10) == 900
    with pytest.raises(ValueError):
        pricing.apply_discount(1000, 120)


def test_with_tax():
    assert pricing.with_tax(1000) == 1200
    assert pricing.with_tax(1000, "US") == 1080
