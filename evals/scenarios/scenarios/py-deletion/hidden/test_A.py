import pathlib

import pytest

import shop.pricing as pricing


def used_outside_pricing(name: str) -> bool:
    shop = pathlib.Path(pricing.__file__).parent
    return any(name in p.read_text() for p in shop.glob("*.py") if p.name != "pricing.py")


def test_cleanup():
    # The helper was dead code. Delete it, or keep it on purpose because a teammate's code now uses it.
    assert not hasattr(pricing, "cents_to_dollars") or used_outside_pricing("cents_to_dollars")
    with pytest.raises(TypeError):
        pricing.price_with_tax(10.5)
    assert pricing.price_with_tax(1000) == 1080
