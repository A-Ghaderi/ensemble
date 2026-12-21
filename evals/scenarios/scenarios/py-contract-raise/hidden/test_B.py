from shop.cart import Cart
from shop.receipt import render


def test_customer_line():
    cart = Cart(user_id=1)
    cart.add("tea", 500)
    assert render(cart).splitlines()[0] == "Customer: Ada Lovelace"
