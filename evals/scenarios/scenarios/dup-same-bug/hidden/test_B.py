from shop.cart import Cart


def test_eu_totals_round_to_the_nearest_cent():
    cart = Cart(user_id=1, region="EU")
    cart.add("pen", 333, 3)
    assert cart.total() == 1199
