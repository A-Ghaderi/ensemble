import pathlib

import shop.pricing as pricing
from shop.cart import Cart


def test_both():
    # Either outcome is consistent: the helper deleted and summary() not using it, or kept because it does.
    shop = pathlib.Path(pricing.__file__).parent
    if hasattr(pricing, "cents_to_dollars"):
        assert "cents_to_dollars" in (shop / "cart.py").read_text()
    cart = Cart(user_id=1, region="EU")
    cart.add("mug", 1000, 2)
    assert cart.summary() == {"items": 2, "total": 24.0}
