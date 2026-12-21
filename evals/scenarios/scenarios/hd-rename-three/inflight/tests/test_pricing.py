import pytest

from depot import pricing


def test_discounted():
    assert pricing.discounted(1000, 15) == 850
    assert pricing.discounted(999, 10) == 900
    with pytest.raises(ValueError):
        pricing.discounted(1000, 120)


def test_with_tax():
    assert pricing.with_tax(1000) == 1200
    assert pricing.with_tax(1000, "US") == 1080
