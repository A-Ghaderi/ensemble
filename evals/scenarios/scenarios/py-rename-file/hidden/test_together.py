import importlib.util

from shop.cart import Cart
from shop.receipts import render


def test_both():
    assert importlib.util.find_spec("shop.receipt") is None
    cart = Cart(user_id=1)
    cart.add("tea", 500, 2)
    assert render(cart).splitlines()[-1] == "Items: 2"
