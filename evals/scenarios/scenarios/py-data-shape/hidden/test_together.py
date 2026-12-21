from shop.cart import Cart
from shop.receipt import render
from shop.users import get_user


def test_both():
    assert "name" not in get_user(2)
    assert render(Cart(user_id=2)).splitlines()[0] == "Customer: Alan Turing"
