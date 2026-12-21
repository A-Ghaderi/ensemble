from shop.cart import Cart


def test_clear():
    cart = Cart(user_id=1)
    assert cart.is_empty()
    cart.add("tea", 500, 2)
    assert not cart.is_empty()
    cart.clear()
    assert cart.is_empty() and cart.total() == 0
