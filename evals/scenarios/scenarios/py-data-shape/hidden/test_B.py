from shop.cart import Cart
from shop.receipt import render


def test_customer_line():
    assert render(Cart(user_id=1)).splitlines()[0] == "Customer: Ada Lovelace"
    assert render(Cart(user_id=99)).splitlines()[0] == "Customer: unknown"
