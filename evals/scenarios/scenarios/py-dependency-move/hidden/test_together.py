import shop.pricing as pricing
from shop.cart import Cart
from shop.receipt import render


def test_both():
    assert not hasattr(pricing, "TAX_RATES")
    cart = Cart(user_id=1, region="EU")
    cart.add("mug", 1000)
    assert "Tax (20%)  $2.00" in render(cart).splitlines()
