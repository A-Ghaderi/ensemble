from shop.cart import Cart


def test_summary():
    cart = Cart(user_id=1)
    cart.add("tea", 500, 3)
    assert cart.summary() == {"items": 3, "total": 16.2}
