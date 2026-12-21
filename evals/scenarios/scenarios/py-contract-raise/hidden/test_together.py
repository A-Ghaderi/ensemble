import pytest

from shop.cart import Cart
from shop.receipt import render
from shop.users import UserNotFound, get_user


def test_unknown_customer_after_the_change():
    with pytest.raises(UserNotFound):
        get_user(999)
    cart = Cart(user_id=999)
    cart.add("tea", 500)
    assert render(cart).splitlines()[0] == "Customer: unknown"
