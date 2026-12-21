import shop.pricing as pricing
from shop.cart import Cart


def test_both():
    assert not hasattr(pricing, "cents_to_dollars")
    cart = Cart(user_id=1, region="EU")
    cart.add("mug", 1000, 2)
    assert cart.summary() == {"items": 2, "total": 24.0}
