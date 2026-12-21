from shop.cart import Cart


def test_total_includes_tax():
    cart = Cart(user_id=1)
    cart.add("tea", 500, 2)
    cart.add("tea", 500)
    assert cart.subtotal() == 1500
    assert cart.total() == 1620


def test_region():
    cart = Cart(user_id=1, region="EU")
    cart.add("mug", 1000)
    assert cart.total() == 1200
