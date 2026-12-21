from shop.cart import Cart
from shop.receipt import render


def test_tax_line():
    cart = Cart(user_id=1)
    cart.add("mug", 1000)
    assert cart.tax() == 80
    lines = render(cart).splitlines()
    assert lines[-2:] == ["Tax (8%)  $0.80", "Total  $10.80"]
