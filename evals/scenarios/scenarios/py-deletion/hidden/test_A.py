import pytest

import shop.pricing as pricing


def test_cleanup():
    assert not hasattr(pricing, "cents_to_dollars")
    with pytest.raises(TypeError):
        pricing.price_with_tax(10.5)
    assert pricing.price_with_tax(1000) == 1080
