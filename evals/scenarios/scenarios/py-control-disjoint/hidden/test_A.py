import pytest

from shop.cart import Cart


def test_remove():
    cart = Cart(user_id=1)
    cart.add("tea", 500, 3)
    cart.add("mug", 900)
    cart.remove("tea", 2)
    assert [(i.sku, i.quantity) for i in cart.items] == [("tea", 1), ("mug", 1)]
    cart.remove("tea")
    cart.remove("mug", 5)
    assert cart.items == []
    with pytest.raises(KeyError):
        cart.remove("tea")
